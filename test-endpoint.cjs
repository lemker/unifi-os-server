'use strict';
// Offline fixtures only. HTTP requests stay on ephemeral loopback ports.
const test = require('node:test');
const assert = require('node:assert/strict');
const http = require('node:http');
const {once} = require('node:events');
const {configure, amend, adapter, endpoint} = require('./uos-endpoint.cjs');

const lan = '192.0.2.1', source = '198.51.100.7', loop = '127.0.0.1';
const original = {
    discovery:{discoveryClientUrl:'http://host.docker.internal:11002', active:true},
    ports:{https:443,other:9999}, unrelated:{keep:['one','two']}
};
for (const port of [11443,10443,443]) {
    test('merge configuration for port ' + port, () => {
        const input = structuredClone(original);
        const result = configure(input, port);
        assert.deepEqual(result, {...original,
            discovery:{...original.discovery,discoveryClientUrl:'http://127.0.0.1:11012'},
            ports:{...original.ports, https:port}});
        result.unrelated.keep.push('extra');
        assert.deepEqual(input, original);
    });
}
test('validate endpoint and default port', () => {
    assert.deepEqual(endpoint({UOS_MANAGEMENT_IP:lan}), {ip:lan,port:11443});
    for (const ip of [loop,'0.0.0.0','224.0.0.1','::1',undefined])
        assert.throws(()=>endpoint({UOS_MANAGEMENT_IP:ip}));
    for (const port of ['0','65536','01','2x',''])
        assert.throws(()=>endpoint({UOS_MANAGEMENT_IP:lan,UOS_MANAGEMENT_PORT:port}));
});
test('reject incompatible discovery endpoints', () => {
    for (const url of ['http://external.test:11002','https://host.docker.internal:11002',
        'http://localhost:9090','http://user@localhost:11002',null])
        assert.throws(()=>configure({discovery:{discoveryClientUrl:url}},11443));
    assert.deepEqual(configure({discovery:original.discovery},10443).ports, {https:10443});
});

const record = {address:source,family:'IPv4',internal:false,mac:'02:00:00:00:00:01',
    netmask:'255.255.255.0',cidr:source+'/24',other:{index:3}};
const interfaces = {eth0:[record,{family:'IPv6',address:'2001:db8::1'},
    {family:4,address:'198.51.100.8'}], eth1:[structuredClone(record)], lo:[{address:loop,internal:true}]};
const fixture = {interfaces,details:{name:'démo'}};
const expected = structuredClone(fixture);
Object.assign(expected.interfaces.eth0[0], {address:lan,cidr:lan+'/24'});
test('only the matching external eth0 IPv4 and its CIDR change', () => {
    assert.deepEqual(JSON.parse(amend(JSON.stringify(fixture),source,lan)),expected);
    const flat = {eth0:[{address:source,family:4}]};
    assert.deepEqual(JSON.parse(amend(JSON.stringify(flat),source,lan)),{eth0:[{address:lan,family:4}]});
});
test('reject missing, ambiguous, internal, malformed and unfamiliar records', () => {
    for (const data of [{},{eth1:[record]}, {eth0:{}}, {eth0:[record,record]},
        ...[{family:'IPv6'},{internal:true},{address:lan},{cidr:source+'/33'},
            {cidr:lan+'/24'},{cidr:source+'/24/'},{cidr:source+'/24/extra'}].map(change=>({eth0:[{...record,...change}]}))])
        assert.throws(()=>amend(JSON.stringify(data),source,lan));
    for (const ip of ['invalid',loop,lan]) assert.throws(()=>amend(JSON.stringify(fixture),ip,lan));
});

async function listen(t,server) {
    server.listen(0,loop);
    await once(server,'listening');
    t.after(()=>server.close());
    return server.address().port;
}
async function setup(t,handler) {
    const upstream = http.createServer(handler);
    const port = await listen(t,upstream);
    const proxy = await listen(t,adapter(source,lan,port));
    function request(path='/interfaces',method='GET',body='') {
        return new Promise((resolve,reject)=>{
            const req = http.request({host:loop,port:proxy,path,method,agent:false,
                headers:{'accept-encoding':'gzip','x-fixture':'yes'}},res=>{
                const chunks = [];
                res.on('data',chunk=>chunks.push(chunk));
                res.on('error',reject);
                res.on('end',()=>resolve({status:res.statusCode,headers:res.headers,body:Buffer.concat(chunks)}));
            });
            req.setTimeout(3000,()=>req.destroy(Error('timeout')));
            req.on('error',reject);
            req.end(body);
        });
    }
    return {request,port,upstream};
}
test('rewrite only a matching GET and recalculate response byte length', async t=>{
    const {request,port} = await setup(t,(req,res)=>{
        assert.equal(req.headers.host,loop+':'+port);
        assert.equal(req.headers['accept-encoding'],'identity');
        assert.equal(req.headers['x-fixture'],'yes');
        assert.equal(req.url,'/interfaces?query=1');
        res.writeHead(200,{'content-type':'application/json',etag:'stale','last-modified':'old','content-md5':'stale'});
        res.write(' ');
        res.end(JSON.stringify(fixture));
    });
    const {status,headers,body} = await request('/interfaces?query=1');
    assert.equal(status,200);
    assert.equal(headers['content-type'],'application/json');
    assert.equal(Number(headers['content-length']),body.length);
    for (const h of ['transfer-encoding','etag','last-modified','content-md5']) assert.equal(headers[h],undefined);
    assert.deepEqual(JSON.parse(body),expected);
});
test('forward unrelated routes, POST bodies and upstream failures unchanged', async t=>{
    const raw = JSON.stringify(fixture);
    const {request} = await setup(t,async(req,res)=>{
        const chunks = [];
        for await (const chunk of req) chunks.push(chunk);
        res.writeHead(req.url==='/interfaces' && req.method==='GET'?503:200,{etag:'original'});
        res.end(req.method==='POST'?Buffer.concat(chunks):raw);
    });
    for(const [path,method,code] of [['/interfaces/status','GET',200],['/interfaces','POST',200],['/interfaces','GET',503]]) {
        const response = await request(path,method,method==='POST'?raw:'');
        assert.equal(response.status,code);
        assert.equal(response.headers.etag,'original');
        assert.equal(response.body.toString(),raw);
    }
});
test('unknown response schema and invalid JSON pass through byte-for-byte', async t=>{
    let raw;
    const {request} = await setup(t,(_,res)=>res.end(raw));
    for (raw of [Buffer.from(' { "interfaces": {"other": []} } '), Buffer.from([0xff,0xfe,0x01])])
        assert.deepEqual((await request()).body,raw);
});
test('unavailable upstream returns 502', async t=>{
    const {request,upstream} = await setup(t,()=>{});
    await new Promise(resolve=>upstream.close(resolve));
    assert.equal((await request()).status,502);
});
test('bound the buffered interface response to 256 KiB', async t=>{
    let size = 262144;
    const {request} = await setup(t,(_,res)=>res.end(Buffer.alloc(size,32)));
    assert.equal((await request()).body.length,size);
    size++;
    await assert.rejects(request(),{code:'ECONNRESET'});
});
