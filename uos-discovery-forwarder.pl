#!/usr/bin/perl

# Broadcast device discovery from 10002 to 10001 on loopback so uos-discovery-client receives it
# Docker forwards published ports as unicast, which only reaches one of the 10001 listeners
# Usage: uos-discovery-forwarder [listen port] [target host:port], Kubernetes uses it as a host network relay

use strict;
use warnings;
use IO::Select;
use Socket qw(AF_INET inet_pton);
use Time::HiRes qw(time);
use IO::Socket::INET;

$| = 1;

# Exit on stop so the port is freed right away, PID 1 ignores signals without a handler
# The image stops with SIGRTMIN+3 (NUM37) for systemd
$SIG{TERM} = $SIG{INT} = $SIG{NUM37} = sub { exit 0 };

my $listen_port = $ARGV[0] // 10002;
my ($target_host, $target_port) = split /:/, ($ARGV[1] // '127.255.255.255:10001');

my $target_addr = inet_aton($target_host) or die "Unable to resolve $target_host\n";
my $target = sockaddr_in($target_port, $target_addr);

my $in = IO::Socket::INET->new(Proto => 'udp', LocalAddr => '0.0.0.0', LocalPort => $listen_port, ReuseAddr => 1)
    or die "Unable to listen on udp $listen_port: $!\n";
my $out = IO::Socket::INET->new(Proto => 'udp', Broadcast => 1)
    or die "Unable to open broadcast socket: $!\n";

print "Forwarding discovery from udp $listen_port to $target_host:$target_port\n";

# Log each device at most every 10 seconds
my %last_logged;

# Only the in-container forwarder can return console replies. Keep the
# positional host relay and device announcements one-way.
my %probes = ("\x01\x00\x00\x00" => "\x01\x00", "\x02\x08\x00\x00" => "\x02\x09");
my $address = inet_pton(AF_INET, $ENV{UOS_MANAGEMENT_IP} // '');
my $port = $ENV{UOS_MANAGEMENT_PORT} // 11443;
my @networks;

sub networks {
    my ($list) = @_;
    return () unless $address && unpack('C', $address) !~ /^(0|127)$/ && unpack('C', $address) < 224;
    return () unless $port =~ /\A[1-9][0-9]{0,4}\z/ && $port <= 65535;
    my @result;
    for my $cidr (split /,/, $list, -1) {
        my ($base, $bits) = $cidr =~ m{\A([0-9.]+)/([1-9]|[12][0-9]|3[0-2])\z};
        return () unless defined $bits;
        my $bytes = inet_pton(AF_INET, $base) or return ();
        my $mask = (0xffffffff << (32 - $bits)) & 0xffffffff;
        push @result, [$mask, unpack('N', $bytes) & $mask];
    }
    return @result;
}

if (!@ARGV && length($ENV{UOS_DISCOVERY_CIDRS} // '')) {
    @networks = networks($ENV{UOS_DISCOVERY_CIDRS});
    warn "Invalid management endpoint or discovery CIDRs, using one-way forwarding\n" unless @networks;
}

sub window_open {
    my $opened = (stat('/run/uos-discovery-window'))[9] // 0;
    my $now = time;
    return $opened <= $now && $now < $opened + 300;
}

# Parse type/length/value fields. Reject unknown layouts instead of sending
# a partial rewrite, preserving the MAC and unrelated metadata byte for byte.
sub console_reply {
    my ($packet, $expected) = @_;
    return unless length($packet) > 4 && substr($packet, 0, 2) eq $expected;
    return unless unpack('n', substr($packet, 2, 2)) == length($packet) - 4;
    my ($model, $ips, $https) = (0, 0, 0);
    for (my $i = 4; $i < length($packet);) {
        return if $i + 3 > length($packet);
        my ($type, $size) = unpack('Cn', substr($packet, $i, 3));
        $i += 3;
        return if $i + $size > length($packet);
        if ($type == 0x0c || $type == 0x15) {
            $model = 1 if substr($packet, $i, $size) eq 'UOSSERVER';
        } elsif ($type == 0x02 || $type == 0x2f) {
            return unless $size == 10;
            substr($packet, $i + 6, 4) = $address;
            ++$ips;
        } elsif ($type == 0x0f) {
            return unless $size == 4 && substr($packet, $i, 4) eq pack('nn', 1, 443);
            substr($packet, $i + 2, 2) = pack('n', $port);
            ++$https;
        }
        $i += $size;
    }
    return unless $model && $ips && $https == 1;
    return $packet;
}

my $select = IO::Select->new($in, $out);
my %pending;
my ($second, $count) = (0, 0);

sub forward {
    my $sender = $in->recv(my $packet, 2048) or return;
    my ($source_port, $source) = sockaddr_in($sender);
    my $number = unpack('N', $source);
    if (@networks && $source_port && exists $probes{$packet} && window_open() &&
        grep { ($number & $_->[0]) == $_->[1] } @networks) {
        # Limit outstanding sockets and bound the number of replies per second.
        my $now = time;
        ($second, $count) = (int($now), 0) if int($now) != $second;
        return if ++$count > 24 || keys(%pending) >= 32;
        my $socket = IO::Socket::INET->new(Proto => 'udp', LocalAddr => '127.0.0.1',
            LocalPort => 0, Broadcast => 1) or return;
        $socket->send($packet, 0, $target) or return;
        $select->add($socket);
        $pending{fileno($socket)} = {
            socket => $socket, peer => $sender, expected => $probes{$packet}, expires => $now + 1
        };
        return;
    }
    $out->send($packet, 0, $target);
    my $ip = inet_ntoa((sockaddr_in($sender))[1]);

    # Fields after the 4 byte header: type (1 byte), length (2 bytes), value
    my %fields;
    my $offset = 4;
    while ($offset + 3 <= length $packet) {
        my ($type, $length) = unpack 'Cn', substr($packet, $offset, 3);
        last if $offset + 3 + $length > length $packet;
        $fields{$type} //= substr($packet, $offset + 3, $length);
        $offset += 3 + $length;
    }
    my $mac = length($fields{0x01} // '') == 6 ? join(':', unpack '(H2)6', $fields{0x01}) : 'unknown';
    my $name = $fields{0x0B} // 'unknown';
    my $model = $fields{0x14} // $fields{0x0C} // 'unknown';

    my $now = int(time);
    if (($last_logged{"$ip $mac"} // 0) <= $now - 10) {
        $last_logged{"$ip $mac"} = $now;
        print "Forwarded discovery from $ip: $name ($model, $mac)\n";
    }
}

while (1) {
    for my $socket ($select->can_read(keys(%pending) ? 0.1 : 1)) {
        if ($socket == $in) {
            forward();
            next;
        }
        my $peer = $socket->recv(my $packet, 65535) or next;
        next if $socket == $out; # Drain replies to one-way broadcasts.
        my $request = $pending{fileno($socket)} or next;
        my ($port, $ip) = sockaddr_in($peer);
        next unless $port == $target_port && unpack('C', $ip) == 127;
        next if time >= $request->{expires} || !window_open();
        my $reply = console_reply($packet, $request->{expected});
        next unless defined $reply;
        $in->send($reply, 0, $request->{peer});
        $request->{expires} = 0;
    }
    for my $fd (keys %pending) {
        next if $pending{$fd}{expires} > time;
        $select->remove($pending{$fd}{socket});
        delete $pending{$fd};
    }
}
