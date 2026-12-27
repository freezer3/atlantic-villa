// Runs the lightbox script of index.html against a minimal fake DOM (no browser) and checks
// which files the lightbox <img> gets. Run by test_lightbox.py: node lightbox_harness.js <html>
const fs = require('node:fs');
const assert = require('node:assert');

const html = fs.readFileSync(process.argv[2], 'utf8');
const begin = html.indexOf('(function () {', html.indexOf('LIGHTBOX ───'));
const script = html.slice(begin, html.indexOf('})();', begin) + 5);

const element = (attributes = {}) => {
  const classes = new Set();
  const listeners = {};
  return {
    style: {},
    listeners,
    classList: {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      contains: (c) => classes.has(c),
      toggle: (c) => (classes.delete(c) ? false : !!classes.add(c)),
    },
    addEventListener: (type, fn) => (listeners[type] = fn),
    getAttribute: (name) => attributes[name] ?? null,
    click: () => listeners.click({}),
    ...attributes,
  };
};
const tile = (name, loaded = '', width = '1800') =>
  element({
    src: `${name}.JPG`,
    srcset: `${name}.webp 1200w, ${name}-1800.webp 1800w`,
    width,
    height: '1350',
    currentSrc: loaded && `https://x.test/${loaded}`,
    parentElement: element(),
  });

function open(tiles, { boxWidth, dpr }) {
  const lbImg = element({ src: '', boxWidth });
  const parts = new Map([['img', lbImg]]);
  const lb = element();
  // As in a browser: no size while the lightbox is display:none.
  Object.defineProperty(lbImg, 'clientWidth', {
    get: () => (lb.classList.contains('open') ? lbImg.boxWidth : 0),
  });
  lb.querySelector = (s) => parts.get(s) || parts.set(s, element()).get(s);
  const gallery = { dataset: { gallery: 'all' }, querySelectorAll: () => tiles };
  const window = element({ devicePixelRatio: dpr, visualViewport: element({ scale: 1 }) });
  const pending = [];
  class Image {
    set src(url) {
      pending.push({ url, load: () => this.onload(), fail: () => this.onerror() });
    }
  }
  const document = {
    getElementById: () => lb,
    querySelectorAll: () => [gallery],
    addEventListener: () => {},
    body: element(),
  };
  new Function('document', 'window', 'location', 'Image', 'trackAnalytics', script)(
    document,
    window,
    new URL('https://x.test/'),
    Image,
    () => {},
  );
  tiles[0].parentElement.click();
  return { lbImg, window, pending, press: (s) => lb.querySelector(s).click() };
}

const phone = { boxWidth: 350, dpr: 3 };

// A phone screen is filled by the copy the tile loaded: nothing else is fetched.
let box = open([tile('a', 'a.webp')], phone);
assert.strictEqual(box.lbImg.src, 'a.webp');
assert.deepStrictEqual(box.pending, []);

// A tile not loaded yet gets the right copy, not the original.
box = open([tile('a')], phone);
assert.strictEqual(box.lbImg.src, 'a.webp');
assert.deepStrictEqual(box.pending, []);

// Zoom fetches the original and swaps it in once loaded.
box.press('.lightbox-zoom');
assert.strictEqual(box.lbImg.src, 'a.webp');
assert.strictEqual(box.pending[0].url, 'a.JPG');
box.pending[0].load();
assert.strictEqual(box.lbImg.src, 'a.JPG');

// A bigger screen: the 1800w copy is enough, loaded tile or not.
box = open([tile('a', 'a.webp')], { boxWidth: 900, dpr: 2 });
assert.deepStrictEqual(
  box.pending.map((p) => p.url),
  ['a-1800.webp'],
);
box = open([tile('a')], { boxWidth: 900, dpr: 2 });
assert.strictEqual(box.lbImg.src, 'a-1800.webp');

// Rotation or fullscreen makes the photo larger: sharpen then. A smaller late file never wins.
box = open([tile('a', 'a.webp')], phone);
box.lbImg.boxWidth = 800;
box.window.listeners.resize();
assert.strictEqual(box.pending[0].url, 'a-1800.webp');
box.press('.lightbox-zoom');
box.pending[1].load();
box.pending[0].load();
assert.strictEqual(box.lbImg.src, 'a.JPG');

// A late file never replaces another photo.
box = open([tile('a', 'a.webp'), tile('b', 'b.webp')], { boxWidth: 900, dpr: 2 });
box.press('.lightbox-next');
box.pending[0].load();
assert.strictEqual(box.lbImg.src, 'b.webp');

// The next photo's copy is fetched ahead and opens sharp, with nothing more to fetch for it.
const files = () => box.pending.map((p) => p.url);
box = open([tile('a', 'a.webp'), tile('b', 'b.webp')], { boxWidth: 900, dpr: 2 });
assert.deepStrictEqual(files(), ['a-1800.webp', 'b-1800.webp']);
box.pending.forEach((p) => p.load());
box.press('.lightbox-next');
assert.strictEqual(box.lbImg.src, 'b-1800.webp');
assert.strictEqual(box.pending.length, 2);

// Never on a phone whose tiles are sharp enough, and never an original.
box = open([tile('a', 'a.webp'), tile('b', 'b.webp')], phone);
assert.deepStrictEqual(files(), []);
box = open([tile('a', 'a.webp'), tile('b', 'b.webp', '3600')], { boxWidth: 1800, dpr: 2 });
assert(!files().includes('b.JPG'));

// A pinch on a phone fetches a bigger file once, and again after a failed download.
box = open([tile('a', 'a.webp')], phone);
box.window.visualViewport.scale = 3;
box.window.visualViewport.listeners.resize();
box.window.visualViewport.listeners.resize();
assert.deepStrictEqual(
  box.pending.map((p) => p.url),
  ['a-1800.webp'],
);
box.pending[0].fail();
assert.strictEqual(box.lbImg.src, 'a.webp');
box.window.visualViewport.listeners.resize();
box.pending[1].load();
assert.strictEqual(box.lbImg.src, 'a-1800.webp');

// A copy that fails to load gives way to the original, and that failing too ends it.
box = open([tile('a', 'a.webp')], phone);
box.lbImg.listeners.error();
assert.strictEqual(box.lbImg.src, 'a.JPG');
box.lbImg.src = 'broken';
box.lbImg.listeners.error();
assert.strictEqual(box.lbImg.src, 'broken');

// Tile not loaded and no copy big enough: the biggest copy shows until the original is in.
box = open([tile('a', '', '3600')], { boxWidth: 1800, dpr: 2 });
assert.strictEqual(box.lbImg.src, 'a-1800.webp');
assert.strictEqual(box.pending[0].url, 'a.JPG');
