// The pinned Link kit remains unchanged. Its token and room storage are generated
// only after installation. Export a private Unix socket, never a LAN listener.
import fs from 'node:fs';
import net from 'node:net';
import http from 'node:http';
import {once} from 'node:events';

const folder = '/data/workspace';
const config = folder + '/private.json';
const socketPath = '/bridge/link.sock';
const state = () => JSON.parse(fs.readFileSync(config, 'utf8'));
process.umask(0o077);

function probe() {
    const {token, port} = state();
    const host = '127.0.0.1:' + port;
    const req = http.request({
        socketPath, method: 'POST', path: '/workspace/rooms',
        headers: {Host: host, Origin: 'http://' + host, Authorization: 'Bearer ' + token,
                  'X-Onedit-Room': '1'},
    }, res => {
        res.resume();
        res.on('end', () => process.exit(res.statusCode === 200 &&
            res.headers['x-onedit-lifetime'] === 'explicit-close-v1' ? 0 : 1));
    });
    req.setTimeout(3000, () => req.destroy());
    req.on('error', () => process.exit(1));
    req.end();
}

function publish(from, name) {
    const path = '/bridge/' + name;
    fs.writeFileSync(path + '.next', fs.readFileSync(from), {mode: 0o600});
    fs.renameSync(path + '.next', path);
}

async function start() {
    const {startWorkspace} = await import('./workspace-server.mjs');
    // Never initialize over a broken restore or silently issue a fresh token.
    const resume = fs.existsSync(folder);
    if (resume && !fs.existsSync(config)) throw new Error('Incomplete Link volume');
    if (!resume && process.env.GALPI_LINK_BOOTSTRAP !== '1') {
        throw new Error('Explicit initialization required');
    }
    if (!resume && fs.readdirSync('/data').length) throw new Error('Expected a new Link volume');
    for (const dir of ['/bridge', '/data']) {
        const stat = fs.lstatSync(dir);
        if (!stat.isDirectory() || stat.uid !== process.getuid() || (stat.mode & 0o077)) {
            throw new Error('Expected private Link volumes');
        }
    }
    const workspace = await startWorkspace(folder, {resume, workers: 1, cacheMiB: 64, port: 23866});
    const {port, listenHost} = state();
    if (listenHost !== '127.0.0.1' || port !== 23866) throw new Error('Link address mismatch');
    publish('./runtime/runtime-files.json', 'runtime-files.json');
    publish('./runtime/index.html', 'index.html');
    publish(config, 'private.json');
    if (fs.existsSync(socketPath)) {
        if (!fs.lstatSync(socketPath).isSocket()) throw new Error('Invalid bridge socket');
        fs.unlinkSync(socketPath);
    }
    const relay = net.createServer(peer => {
        const local = net.connect(port, listenHost);
        const end = () => { local.destroy(); peer.destroy(); };
        for (const stream of [peer, local]) {
            stream.on('error', end);
            stream.on('close', end);
        }
        local.pipe(peer).pipe(local);
    });
    relay.listen(socketPath);
    await once(relay, 'listening');
    const stop = async () => {
        relay.close();
        await workspace.close();
        process.exit(0);
    };
    process.once('SIGTERM', stop);
    process.once('SIGINT', stop);
}

try {
    if (process.argv[2] === '--probe') probe();
    else await start();
} catch {
    console.error('Link startup or readiness failed. Check the pinned kit and dedicated volumes.');
    process.exit(1);
}
