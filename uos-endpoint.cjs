'use strict';

const http = require('node:http');
const net = require('node:net');
const os = require('node:os');
const {setTimeout: delay} = require('node:timers/promises');
const loop = '127.0.0.1';
const localPort = 11012;
const discoveryPort = 11002;

function check(condition) {
    if (!condition) throw Error('Unsupported bridge settings or interface data');
}

function endpoint(env) {
    const ip = env.UOS_MANAGEMENT_IP;
    const port = env.UOS_MANAGEMENT_PORT ?? '11443';
    check(net.isIPv4(ip));
    const first = Number(ip.split('.')[0]);
    check(first > 0 && first !== 127 && first < 224);
    check(/^[1-9][0-9]{0,4}$/.test(port) && Number(port) <= 65535);
    return {ip, port:Number(port)};
}

function configure(original, port) {
    const cfg = structuredClone(original);
    const url = new URL(cfg.discovery.discoveryClientUrl);
    check(url.protocol === 'http:' && url.port === String(discoveryPort));
    check(['host.docker.internal', 'host.containers.internal', loop, 'localhost'].includes(url.hostname));
    check(!url.username && !url.password && url.pathname === '/' && !url.search && !url.hash);
    check(cfg.ports === undefined || (cfg.ports && typeof cfg.ports === 'object' && !Array.isArray(cfg.ports)));
    cfg.discovery.discoveryClientUrl = 'http://' + loop + ':' + localPort;
    cfg.ports = {...cfg.ports, https:port};
    return cfg;
}

function addresses(data) {
    const interfaces = data?.interfaces ?? data;
    check(Array.isArray(interfaces?.eth0));
    return interfaces.eth0.filter(x => !x?.internal && (x?.family === 'IPv4' || x?.family === 4));
}

function amend(body, source, advertised) {
    check(net.isIPv4(source) && source !== advertised && !source.startsWith('127.'));
    const data = JSON.parse(body);
    const matches = addresses(data).filter(x => x.address === source);
    check(matches.length === 1);
    const record = matches[0];
    if (record.cidr != null) {
        const [ip, prefix, extra] = record.cidr.split('/');
        check(ip === source && extra === undefined && /^([0-9]|[1-2][0-9]|3[0-2])$/.test(prefix));
        record.cidr = advertised + '/' + prefix;
    }
    record.address = advertised;
    return JSON.stringify(data);
}

// Only the container's discovery client is an upstream. Stream other routes
// unchanged and bound buffering to the small interface response.
function adapter(source, advertised, upstream = discoveryPort) {
    return http.createServer((req, res) => {
        const target = req.method === 'GET' && req.url.split('?')[0] === '/interfaces';
        const headers = {...req.headers, host:loop + ':' + upstream};
        if (target) headers['accept-encoding'] = 'identity';
        const send = http.request({host:loop, port:upstream, method:req.method, path:req.url, headers}, incoming => {
            incoming.on('error', () => res.destroy());
            res.on('close', () => incoming.destroy());
            if (!target || incoming.statusCode !== 200) {
                res.writeHead(incoming.statusCode, incoming.headers);
                incoming.pipe(res);
                return;
            }
            const parts = [];
            let length = 0;
            incoming.on('data', chunk => {
                length += chunk.length;
                if (length > 262144) {
                    incoming.destroy();
                    res.destroy();
                    return;
                }
                parts.push(chunk);
            });
            incoming.on('end', () => {
                let body = Buffer.concat(parts);
                const h = {...incoming.headers};
                try {
                    body = Buffer.from(amend(body, source, advertised));
                    for (const key of ['transfer-encoding','etag','last-modified','content-md5'])
                        delete h[key];
                    h['content-length'] = body.length;
                } catch {
                    // Unknown schemas stay byte-for-byte intact.
                }
                res.writeHead(200, h);
                res.end(body);
            });
        });
        send.on('error', () => {
            if (res.headersSent) return res.destroy();
            res.writeHead(502).end();
        });
        if (target) send.setTimeout(5000, () => send.destroy());
        req.on('error', () => send.destroy());
        res.on('close', () => send.destroy());
        req.pipe(send);
    });
}

async function ready(ip) {
    // A cold boot may start both discovery services at the same time.
    for (let i = 0; i < 10; i++) {
        try {
            const res = await fetch('http://' + loop + ':' + localPort + '/interfaces',
                {redirect:'error', signal:AbortSignal.timeout(750)});
            check(res.ok && addresses(await res.json()).some(x => x.address === ip));
            return;
        } catch {
            await delay(250);
        }
    }
    throw Error('Discovery adapter unavailable');
}

async function main(mode) {
    const {ip, port} = endpoint(process.env);
    if (mode === 'validate') return;
    if (mode === 'serve') {
        const records = addresses(os.networkInterfaces());
        check(records.length === 1 && records[0].address !== ip);
        adapter(records[0].address, ip).listen(localPort, loop);
        return;
    }
    check(mode === 'configure');
    const cfg = configure(JSON.parse(process.env.NODE_CONFIG), port);
    await ready(ip);
    process.stdout.write(JSON.stringify(cfg));
}

module.exports = {endpoint, configure, amend, adapter};
if (require.main === module) main(process.argv[2]).catch(() => {
    // NODE_CONFIG can contain private values. Never log parser exceptions.
    console.error('Bridge endpoint unavailable or configuration incompatible');
    process.exitCode = 1;
});
