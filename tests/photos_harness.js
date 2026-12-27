// Runs sw.js with a fake network and storage: node photos_harness.js path/to/sw.js
const assert = require('node:assert');
const fs = require('node:fs');
const vm = require('node:vm');

const SITE = 'https://atlanticvilla.net';
const code = fs.readFileSync(process.argv[2], 'utf8');

function worker({ storage = true } = {}) {
  const handlers = {};
  const saved = new Map();
  const files = {}; // path -> body; missing = 404
  const asked = [];
  const net = { up: true };
  const photos = {
    match: async (url) => saved.get(url)?.clone(),
    put: async (url, response) => void saved.set(url, response),
    delete: async (url) => saved.delete(url),
  };
  const fakeFetch = async (request, { method = 'GET' } = {}) => {
    const { pathname } = new URL(request.url || request);
    asked.push(`${method} ${pathname}`);
    if (!net.up) throw new TypeError('Failed to fetch');
    const body = files[pathname];
    if (body === undefined) return new Response('', { status: 404 });
    return new Response(method === 'HEAD' ? null : body, {
      headers: { 'content-length': String(body.length) },
    });
  };
  vm.runInNewContext(code, {
    self: {
      addEventListener: (type, handler) => (handlers[type] = handler),
      location: { origin: SITE },
    },
    caches: { open: async () => (storage ? photos : Promise.reject(new Error('denied'))) },
    fetch: fakeFetch,
    URL,
  });
  // What a guest sees for a file, and what was asked from the network. null = not ours.
  const view = async (path, method = 'GET') => {
    asked.length = 0;
    const later = [];
    let answer = null;
    handlers.fetch({
      request: { url: path.startsWith('http') ? path : SITE + path, method },
      respondWith: (promise) => (answer = promise),
      waitUntil: (promise) => later.push(promise),
    });
    const body = answer && (await (await answer).text());
    await Promise.all(later);
    return [body, ...asked];
  };
  return { files, net, view };
}

async function main() {
  const PHOTO = '/images/tiles/Pool1.webp';
  const get = `GET ${PHOTO}`;
  const head = `HEAD ${PHOTO}`;

  const { files, net, view } = worker();
  files[PHOTO] = 'pool';
  assert.deepStrictEqual(await view(PHOTO), ['pool', get], 'first view downloads');
  assert.deepStrictEqual(await view(PHOTO), ['pool', head], 'next view only asks for the size');

  net.up = false;
  assert.deepStrictEqual(await view(PHOTO), ['pool', head], 'shown without a connection');
  net.up = true;

  files[PHOTO] = 'new pool';
  assert.deepStrictEqual(await view(PHOTO), ['pool', head], 'replaced: noticed');
  assert.deepStrictEqual(await view(PHOTO), ['new pool', get], 'replaced: next view has it');

  delete files[PHOTO];
  await view(PHOTO);
  assert.deepStrictEqual(await view(PHOTO), ['', get], 'deleted photo is gone');
  files[PHOTO] = 'back';
  assert.deepStrictEqual(await view(PHOTO), ['back', get], 'a 404 is never saved');

  for (const path of ['/', '/pl/', '/ical/cliffs.ics', '/videos/hero-mobile.mp4', '/sw.js'])
    assert.deepStrictEqual(await view(path), [null], `${path} never comes from the worker`);
  assert.deepStrictEqual(await view('https://example.com/images/x.jpg'), [null], 'other sites');

  const locked = worker({ storage: false });
  locked.files[PHOTO] = 'pool';
  assert.deepStrictEqual(await locked.view(PHOTO), ['pool', get], 'no storage: from the network');
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
