// Runs the calendar script of index.html against a minimal fake DOM (no browser): a fixed
// clock, fake feeds, timers that run on demand. Run by test_calendar.py, once per time zone:
// node calendar_harness.js <index.html> <folder with .ics fixtures>
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert');

const html = fs.readFileSync(process.argv[2], 'utf8');
const fixture = (name) => fs.readFileSync(path.join(process.argv[3], `${name}.ics`), 'utf8');
const script = html.slice(html.indexOf('// ─── CALENDAR ─'), html.indexOf('// ─── INQUIRY FORM'));

const calendar = (...events) =>
  ['BEGIN:VCALENDAR', ...events.flatMap((e) => ['BEGIN:VEVENT', ...e, 'END:VEVENT']), 'END:VCALENDAR']
    .join('\r\n') + '\r\n';
const stay = (from, to, ...more) => [
  `DTSTART;VALUE=DATE:${from}`,
  `DTEND;VALUE=DATE:${to}`,
  ...more,
];
const settle = () => new Promise((resolve) => setImmediate(resolve));

// serve(url, options) answers a feed request: a body, an Error, or a promise.
function open(serve, { now = [2026, 3, 20, 12], hash = '' } = {}) {
  const clock = { now: new Date(...now).getTime() };
  class FakeDate extends Date {
    constructor(...args) {
      super(...(args.length ? args : [clock.now]));
    }
    static now() {
      return clock.now;
    }
  }
  const element = (dataset = {}) => {
    const listeners = {};
    return {
      dataset,
      listeners,
      classList: { toggle: () => {} },
      addEventListener: (type, run) => (listeners[type] = run),
      click: (event = {}) => listeners.click(event),
      focus() {
        document.activeElement = this;
      },
    };
  };
  const parts = new Map();
  const part = (selector) => parts.get(selector) || parts.set(selector, element()).get(selector);
  const tabs = ['whole', 'cliffs', 'gardens'].map((calView) => element({ calView }));
  const document = {
    ...element(),
    documentElement: { lang: 'en' },
    getElementById: () => ({ querySelector: part }),
    querySelectorAll: () => tabs,
  };
  let timers = [];
  let scrollTo;
  let idle;
  const requests = [];
  const tracked = [];
  const window = {
    ...element(),
    location: { hash },
    requestIdleCallback: (run) => (idle = run),
    IntersectionObserver: class {
      constructor(run) {
        scrollTo = (isIntersecting) => run([{ isIntersecting }]);
      }
      observe() {}
    },
  };
  const scope = {
    document,
    window,
    Date: FakeDate,
    requestIdleCallback: window.requestIdleCallback,
    IntersectionObserver: window.IntersectionObserver,
    trackAnalytics: (name, params) => tracked.push([name, params]),
    setTimeout: (run, ms) => {
      const timer = { run, ms };
      timers.push(timer);
      return timer;
    },
    clearTimeout: (timer) => (timers = timers.filter((t) => t !== timer)),
    fetch: async (url, options) => {
      requests.push(url);
      const body = await Promise.race([
        serve(url, options),
        new Promise((_, reject) => options.signal.addEventListener('abort', () => reject(new Error('aborted')))),
      ]);
      if (body instanceof Error) throw body;
      return typeof body === 'number' ? { ok: false, status: body } : { ok: true, text: async () => body };
    },
  };
  new Function(
    ...Object.keys(scope),
    `const DEFAULT_LANG = 'en'; let calMonth; let currentView = 'whole';\n${script}`
  )(...Object.values(scope));

  const cells = () =>
    [...part('tbody').innerHTML.matchAll(/<td data-date="([^"]+)" class="([^"]*)">(.*?)<\/td>/g)].map(
      ([, date, classes, content]) => ({
        date,
        classes: classes.split(' '),
        price: (/€\d+/.exec(content) || [''])[0],
      })
    );
  return {
    clock,
    document,
    window,
    requests,
    tracked,
    cells,
    part,
    scrollTo: (near) => scrollTo(near),
    idle: () => idle(),
    tab: (view) => tabs.find((t) => t.dataset.calView === view).click(),
    title: () => part('.cal-title').textContent,
    day: (date) => {
      const cell = cells().find((c) => c.date === date);
      if (cell.classes.includes('is-unknown')) return cell.price ? 'BROKEN' : 'unknown';
      if (cell.classes.includes('booked-full')) return cell.price ? 'BROKEN' : 'full';
      if (cell.classes.includes('booked-partial')) return cell.price ? 'BROKEN' : 'partial';
      return cell.price;
    },
    status: () =>
      part('.cal-status').hidden
        ? ''
        : (part('.cal-checking').hidden ? '' : 'checking') +
          (part('.cal-unknown').hidden ? '' : 'unknown') +
          (part('.cal-retry').hidden ? '' : '+retry'),
    runTimer: async (longest) => {
      const timer = timers.sort((a, b) => a.ms - b.ms)[longest ? timers.length - 1 : 0];
      timers = timers.filter((t) => t !== timer);
      timer.run();
      await settle();
      return timer.ms;
    },
  };
}

// Days of the Cliffs tab that are booked, from the month on screen on, as "MM-DD ...".
async function bookedIn(ics, { now, months = 1 } = {}) {
  const page = open(() => ics, { now });
  page.tab('cliffs');
  page.scrollTo(true);
  await settle();
  if (page.status()) return page.status();
  const days = new Set();
  for (let i = 0; i < months; i++) {
    page.cells().forEach((c) => c.classes.includes('booked-full') && days.add(c.date));
    page.part('.cal-next').click();
  }
  return [...days].map((date) => date.slice(5)).join(' ');
}

const EMPTY = calendar();
const APRIL = calendar(stay('20260422', '20260424'));

const tests = {
  async 'checkout day is free, one apartment booked is partial, both is full'() {
    const page = open((url) =>
      url.includes('cliffs') ? APRIL : calendar(stay('20260423', '20260425'))
    );
    page.idle();
    await settle();
    assert.equal(page.status(), '');
    assert.deepEqual(
      ['21', '22', '23', '24', '25'].map((d) => page.day(`2026-04-${d}`)),
      ['€270', 'partial', 'full', 'partial', '€270']
    );
    page.tab('cliffs');
    assert.deepEqual(['23', '24'].map((d) => page.day(`2026-04-${d}`)), ['full', '€150']);
    page.tab('gardens');
    assert.deepEqual(['22', '23'].map((d) => page.day(`2026-04-${d}`)), ['€120', 'full']);
  },

  async 'months, languages, analytics'() {
    const page = open(() => EMPTY, { now: [2026, 11, 20] });
    assert.equal(page.title(), 'December 2026');
    assert(page.part('tbody').innerHTML.includes('aria-label="January 1, 2027"'));
    assert.equal(page.tracked.length, 0);
    page.scrollTo(true);
    page.scrollTo(false);
    page.scrollTo(true);
    assert(page.part('.cal-prev').disabled && page.part('.cal-today').disabled);
    assert.equal(page.cells()[0].date, '2026-12-01'); // the grid starts on Monday 30 November
    page.part('.cal-next').click();
    page.document.documentElement.lang = 'pl';
    page.tab('gardens');
    assert.equal(page.title(), 'styczeń 2027');
    assert.match(page.part('thead').innerHTML, /^<tr><th scope="col" aria-label="poniedziałek">/);
    page.part('.cal-next').click();
    page.part('.cal-prev').click();
    assert(!page.part('.cal-prev').disabled);
    page.part('.cal-today').click();
    const cell = { dataset: { date: '2026-12-24' } };
    page.part('.cal-grid').click({ target: { closest: () => cell } });
    const nav = (direction, target_month, apartment_view) => [
      'calendar_nav',
      { direction, target_month, apartment_view },
    ];
    assert.deepEqual(page.tracked, [
      ['calendar_load', { apartment_view: 'whole' }],
      nav('next', '2027-01', 'whole'),
      nav('next', '2027-02', 'gardens'),
      nav('prev', '2027-01', 'gardens'),
      nav('today', '2026-12', 'gardens'),
      ['calendar_date_click', { date: '2026-12-24', apartment_view: 'gardens' }],
    ]);
  },

  async 'feeds are read once, when idle or when the calendar is near'() {
    for (const start of [
      (page) => page.idle(),
      (page) => page.scrollTo(true),
      () => {},
    ]) {
      const page = open(() => EMPTY, { hash: start.length ? '' : '#calendar-section' });
      start(page);
      assert.deepEqual(page.requests, ['ical/cliffs.ics', 'ical/gardens.ics']);
      page.scrollTo(true);
      await settle();
      page.tab('cliffs');
      assert.equal(page.requests.length, 2);
      page.clock.now += 11 * 60000; // older than the HTTP cache: read again
      page.tab('gardens');
      assert.equal(page.requests.length, 4);
    }
  },

  async 'no free day before the feeds are in, or when one is not a calendar'() {
    const cut = APRIL.slice(0, -20);
    for (const bad of [new Error('offline'), 404, '', '<!doctype html>', cut]) {
      const page = open((url) => (url.includes('cliffs') ? bad : EMPTY));
      page.scrollTo(true);
      assert.equal(page.status(), 'checking');
      assert(page.cells().every((c) => page.day(c.date) === 'unknown'));
      await settle();
      assert.equal(page.status(), 'unknown+retry');
      assert(page.cells().every((c) => page.day(c.date) === 'unknown'));
      page.tab('cliffs');
      assert.equal(page.day('2026-04-22'), 'unknown');
      page.tab('gardens'); // needs only the feed that works
      assert.equal(page.status(), '');
      assert.equal(page.day('2026-04-22'), '€120');
      const errors = page.tracked.filter(([name]) => name === 'calendar_load_error');
      assert.equal(errors.length, 1);
      assert.match(errors[0][1].resource, /^ical\/cliffs\.ics: ./);
    }
  },

  async 'a failed feed comes back by itself or with the button'() {
    const recover = {
      delay: (page) => page.runTimer(),
      scroll: (page) => page.scrollTo(true),
      tab: (page) => page.tab('cliffs'),
      online: (page) => page.window.listeners.online(),
      button: (page) => {
        page.part('.cal-retry').focus();
        page.part('.cal-retry').click();
        assert.equal(page.status(), 'checking+retry');
      },
    };
    for (const [name, act] of Object.entries(recover)) {
      let up = false;
      const page = open((url, { cache }) => {
        if (up) assert.equal(cache, 'no-store');
        return up || url.includes('gardens') ? APRIL : 500;
      });
      page.scrollTo(true);
      await settle();
      assert.equal(page.status(), 'unknown+retry');
      up = true;
      act(page);
      await settle();
      assert.equal(page.status(), '', name);
      assert.equal(page.day('2026-04-22'), 'full', name);
      if (name === 'button')
        assert.equal(page.document.activeElement, page.part('.cal-next'), 'focus lost');
    }
  },

  async 'a hung feed times out, retries wait longer and longer'() {
    const page = open(() => new Promise(() => {}));
    page.tab('cliffs');
    await settle();
    assert.equal(page.status(), 'checking');
    assert.equal(await page.runTimer(), 30000);
    await page.runTimer(true); // the other feed's timeout
    assert.equal(page.status(), 'unknown+retry');
    const failing = open((url) => (url.includes('cliffs') ? 500 : EMPTY));
    failing.scrollTo(true);
    await settle();
    const delays = [];
    for (let i = 0; i < 8; i++) delays.push(await failing.runTimer());
    assert.deepEqual(delays.slice(0, 3), [5000, 10000, 20000]);
    assert.equal(delays[7], 300000);
  },

  async 'a failed refresh keeps the bookings for a day, not longer'() {
    let up = true;
    const page = open(() => (up ? APRIL : 500));
    page.scrollTo(true);
    await settle();
    up = false;
    page.clock.now += 3600000;
    page.scrollTo(true);
    await settle();
    assert.equal(page.day('2026-04-22'), 'full');
    page.clock.now += 86400000;
    page.document.listeners.visibilitychange();
    await settle();
    assert.equal(page.day('2026-04-22'), 'unknown');
  },

  async 'a tab left open moves on to the new day and month'() {
    const page = open(() => EMPTY, { now: [2026, 3, 30, 23] });
    const today = () => page.cells().find((c) => c.classes.includes('is-today')).date;
    assert.equal(today(), '2026-04-30');
    page.clock.now += 2 * 3600000;
    page.document.listeners.visibilitychange();
    assert.equal(today(), '2026-05-01');
    assert.equal(page.title(), 'May 2026');
  },

  async 'fixtures: folded, one night, timed, repeating'() {
    const booked = (name, now) => bookedIn(fixture(name), { now });
    assert.equal(await booked('empty'), '');
    assert.equal(await booked('single_day', [2026, 4, 1]), '05-01');
    assert.equal(await booked('timed_event', [2026, 5, 1]), '06-01');
    assert.equal(
      await booked('folded_description', [2026, 7, 1]),
      '08-10 08-11 08-12 08-13 08-14 08-15 08-16'
    );
    const winter = await booked('rrule_event', [2027, 11, 1]);
    assert.match(winter, /^12-20 12-21 .* 12-31 01-01 01-02 01-03 01-04$/);
    // 2028 is in EXDATE
    assert.equal(await booked('rrule_event', [2028, 11, 1]), '');
  },

  async 'dates: no DTEND, end before start, year end, clock changes'() {
    assert.equal(await bookedIn(calendar(['DTSTART;VALUE=DATE:20260415'])), '04-15');
    assert.equal(await bookedIn(calendar(stay('20260415', '20260401'))), '04-15');
    assert.equal(
      await bookedIn(calendar(stay('20261230', '20270102')), { now: [2026, 11, 1] }),
      '12-30 12-31 01-01'
    );
    assert.equal(
      await bookedIn(calendar(stay('20260328', '20260331')), { now: [2026, 2, 1] }),
      '03-28 03-29 03-30'
    );
    assert.equal(
      await bookedIn(calendar(stay('20261024', '20261027')), { now: [2026, 9, 1] }),
      '10-24 10-25 10-26'
    );
  },

  async 'a UTC time falls on the day it is where the visitor is'() {
    const at = new Date(Date.UTC(2026, 3, 15, 23, 30));
    const date = `04-${at.getDate()}`;
    assert.equal(
      await bookedIn(calendar(['DTSTART:20260415T233000Z', 'DTEND:20260415T234500Z'])),
      date
    );
  },

  async 'repeating bookings'() {
    const repeat = (rule, ...more) =>
      bookedIn(calendar(stay('20260403', '20260405', `RRULE:${rule}`, ...more)));
    assert.equal(await repeat('FREQ=DAILY;INTERVAL=10;COUNT=2'), '04-03 04-04 04-13 04-14');
    // as Google writes "every week on Friday"
    assert.equal(
      await repeat('FREQ=WEEKLY;WKST=MO;UNTIL=20260417;BYDAY=FR', 'EXDATE;VALUE=DATE:20260410'),
      '04-03 04-04 04-17 04-18'
    );
    assert.equal(await repeat('FREQ=MONTHLY;BYMONTHDAY=3'), '04-03 04-04 05-03 05-04');
    assert.equal(await repeat('FREQ=YEARLY;INTERVAL=2'), '04-03 04-04');
    // no end: still booked decades later
    assert.equal(
      await bookedIn(calendar(stay('20100403', '20100404', 'RRULE:FREQ=YEARLY')), {
        now: [2060, 3, 1],
      }),
      '04-03'
    );
    // no 31st: that month is skipped
    assert.equal(
      await bookedIn(calendar(stay('20260131', '20260201', 'RRULE:FREQ=MONTHLY;COUNT=3')), {
        now: [2026, 0, 1],
        months: 6,
      }),
      '01-31 03-31 05-31'
    );
    // UNTIL and EXDATE in UTC, start on the villa's clock (UTC+1 in summer)
    const timed = (...more) =>
      bookedIn(
        calendar([
          'DTSTART;TZID=Atlantic/Canary:20260403T003000',
          'DTEND;TZID=Atlantic/Canary:20260403T100000',
          ...more,
        ])
      );
    assert.equal(
      await timed('RRULE:FREQ=DAILY;UNTIL=20260405T233000Z', 'EXDATE:20260403T233000Z'),
      '04-03 04-05 04-06'
    );
  },

  async 'an occurrence moved to other days'() {
    const series = stay('20260403', '20260404', 'RRULE:FREQ=WEEKLY;COUNT=3', 'UID:a');
    const moved = stay('20260414', '20260416', 'RECURRENCE-ID;VALUE=DATE:20260410', 'UID:a');
    assert.equal(await bookedIn(calendar(series, moved)), '04-03 04-14 04-15 04-17');
    assert.equal(await bookedIn(calendar(moved, series)), '04-03 04-14 04-15 04-17');
  },

  async 'what it does not understand is unknown, never free'() {
    for (const line of [
      'RRULE:FREQ=WEEKLY;BYDAY=FR,SA',
      'RRULE:FREQ=WEEKLY;BYDAY=SA',
      'RRULE:FREQ=MONTHLY;BYDAY=1FR',
      'RRULE:FREQ=YEARLY;BYMONTHDAY=3',
      'RRULE:FREQ=HOURLY',
      'RRULE:FREQ=DAILY;INTERVAL=0',
      'RRULE:FREQ=DAILY;UNTIL=soon',
      'RDATE;VALUE=DATE:20260420',
      'RECURRENCE-ID;RANGE=THISANDFUTURE;VALUE=DATE:20260420',
      'DTEND;VALUE=DATE:20260231',
    ])
      assert.equal(
        await bookedIn(calendar(stay('20260403', '20260405', line))),
        'unknown+retry',
        line
      );
    assert.equal(await bookedIn(calendar(['DTEND;VALUE=DATE:20260405'])), 'unknown+retry');
  },
};

(async () => {
  for (const [name, run] of Object.entries(tests))
    await run().catch((err) => {
      console.error(`FAILED: ${name}\n${err.stack}`);
      process.exitCode = 1;
    });
})();
