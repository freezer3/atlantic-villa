const pause = (ms) => new Promise((done) => setTimeout(done, ms));
const daysOf = (selector) =>
  [...document.querySelectorAll('#calendar .fc-daygrid-day:not(.fc-day-other)' + selector)].map(
    (cell) => cell.dataset.date
  );
const appears = async (selector) => {
  for (let tries = 0; tries < 200; tries++) {
    if (document.querySelector(selector)) return;
    await pause(100);
  }
  throw new Error(selector + ' never appeared');
};

const lookAt = async (view) => {
  document.querySelector(`.cal-tab[data-cal-view="${view}"]`).click();
  return readCalendar(view);
};

const readCalendar = async (view) => {
  await appears('#calendar .booked-full');
  await pause(300);
  const wrongPrices = [...document.querySelectorAll('#calendar .fc-daygrid-day[data-date]')]
    .filter((cell) => !cell.matches('.booked-full, .booked-partial'))
    .map((cell) => {
      const date = new Date(cell.dataset.date + 'T00:00:00');
      const shown = cell.querySelector('.price-overlay')?.textContent;
      const right = '€' + pricing[view][seasonFor(date)];
      return shown === right ? null : `${cell.dataset.date}: ${shown}, not ${right}`;
    })
    .filter(Boolean);
  return {
    full: daysOf('.booked-full'),
    partial: daysOf('.booked-partial'),
    bookedWithPrice: [
      ...daysOf('.booked-full:has(.price-overlay)'),
      ...daysOf('.booked-partial:has(.price-overlay)'),
    ],
    wrongPrices,
  };
};

const photosOnDevice = async () => {
  const saved = async () => (await (await caches.open('photos')).keys()).map(({ url }) => url);
  let loaded, notSaved;
  for (let tries = 0; tries < 100; tries++) {
    loaded = performance.getEntriesByType('resource').filter(({ name }) => /[/]images[/]/.test(name));
    const urls = await saved();
    notSaved = loaded.map(({ name }) => name).filter((name) => !urls.includes(name));
    if (loaded.length && !notSaved.length) break;
    await pause(100);
  }
  return { loaded: loaded.length, notSaved };
};

const cardOpens = async (card, id) => {
  const links = [...document.querySelectorAll(`.option-card:nth-child(${card}) a.btn`)];
  links.find((link) => link.offsetParent).click();
  return sectionShown(id);
};

const sectionShown = async (id) => {
  await pause(300);
  const menu = document.querySelector('.nav').getBoundingClientRect().bottom;
  const inView = (element) => {
    const { top, bottom, height } = element.getBoundingClientRect();
    return height > 0 && top >= menu && bottom <= innerHeight;
  };
  const heading = [...document.querySelectorAll(`#${id} :is(h2, h3)`)].find((h) => h.offsetParent);
  const tab = document.querySelector('.apt-tab.active');
  return { heading: !!heading && inView(heading), tabInView: inView(tab), tab: tab.dataset.apt };
};

const followLinks = async () => {
  const clickTab = (name) => document.querySelector(`.apt-tab[data-apt="${name}"]`).click();
  const seen = { 'address on arrival': await sectionShown('apt-gardens') };
  seen['cliffs card'] = await cardOpens(2, 'apt-cliffs');
  seen['gardens card'] = await cardOpens(3, 'apt-gardens');
  clickTab('cliffs');
  seen['gardens card again'] = await cardOpens(3, 'apt-gardens');
  seen['whole villa card'] = await cardOpens(1, 'pricing');
  clickTab('cliffs');
  location.hash = '#apt-gardens';
  seen['address in an open page'] = await sectionShown('apt-gardens');
  clickTab('cliffs');
  location.hash = '#pricing';
  await pause(300);
  history.back();
  await pause(300);
  seen['back after another tab'] = await sectionShown('apt-cliffs');
  return seen;
};

const connection = (state) => fetch('/connection/' + state, { cache: 'no-store' });

// Each way a photo lost with the connection is asked for again: ms until it is back.
const lostPhoto = async () => {
  const photo = document.querySelector('.remote-work-media img');
  photo.scrollIntoView({ behavior: 'instant' });
  await pause(2500); // the one look the page takes at its start is over
  let failures;
  photo.addEventListener('error', () => failures++);
  const until = async (done) => {
    for (let tries = 0; tries < 200 && !done(); tries++) await pause(50);
    return done();
  };
  const back = {};
  const signs = {
    none: () => {},
    online: () => window.dispatchEvent(new Event('online')),
    visibilitychange: () => document.dispatchEvent(new Event('visibilitychange')),
    'another photo': () => {
      const other = photo.cloneNode();
      other.src = 'images/speedtest.jpg?other';
      photo.before(other);
    },
  };
  for (const sign in signs) {
    failures = 0;
    await connection('lost');
    photo.src = `images/speedtest.jpg?${sign}`;
    // The next try by the clock is then 4 s away, or 8 s: another photo answers after 2 s.
    const enough = sign === 'another photo' ? 2 : 1;
    if (!(await until(() => failures > enough))) throw new Error('the photo was not lost: ' + sign);
    await connection('back');
    const start = performance.now();
    signs[sign]();
    back[sign] = (await until(() => photo.naturalWidth)) ? performance.now() - start : null;
  }
  return back;
};

const usePage = async () => {
  await new Promise((done) => addEventListener('load', done));
  await pause(300);
  const links = await followLinks();
  document.getElementById('calendar-section').scrollIntoView({ behavior: 'instant' });
  await appears('#calendar .cal-status[hidden]');
  document.querySelector('#calendar .fc-next-button').click();
  const views = { 'no tab clicked': await readCalendar('whole') };
  for (const view of ['cliffs', 'gardens', 'whole']) views[view] = await lookAt(view);
  document.querySelector('.inquiry-form').dispatchEvent(new Event('submit', { cancelable: true }));
  const photos = await photosOnDevice();
  const formNext = document.getElementById('form-next').value;
  // The same code runs on every page: once is enough for what takes this long.
  const lost = location.pathname === '/preview/' ? await lostPhoto() : {};
  return { links, views, photos, lostPhoto: lost, page: location.href, formNext };
};

usePage()
  .catch((error) => {
    pageErrors.push(String(error));
    return { links: {}, views: {}, photos: {}, lostPhoto: {}, page: location.href, formNext: '' };
  })
  .then((seen) =>
    fetch('/report', { method: 'POST', body: JSON.stringify({ ...seen, errors: pageErrors }) })
  );
