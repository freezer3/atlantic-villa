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

const usePage = async () => {
  await new Promise((done) => addEventListener('load', done));
  await pause(300);
  document.getElementById('calendar-section').scrollIntoView({ behavior: 'instant' });
  await appears('#calendar .cal-status[hidden]');
  document.querySelector('#calendar .fc-next-button').click();
  const views = { 'no tab clicked': await readCalendar('whole') };
  for (const view of ['cliffs', 'gardens', 'whole']) views[view] = await lookAt(view);
  document.querySelector('.inquiry-form').dispatchEvent(new Event('submit', { cancelable: true }));
  return { views, page: location.href, formNext: document.getElementById('form-next').value };
};

usePage()
  .catch((error) => {
    pageErrors.push(String(error));
    return { views: {}, page: location.href, formNext: '' };
  })
  .then((seen) =>
    fetch('/report', { method: 'POST', body: JSON.stringify({ ...seen, errors: pageErrors }) })
  );
