// Reads one site feed (stdin) with the calendar code of index.html, as a visitor's browser would:
// node read_calendar.js <index.html> < feed.ics
// Exits 3 with the reason when the calendar on the site would show the days as unknown.
const fs = require('node:fs');

const html = fs.readFileSync(process.argv[2], 'utf8');
const reader = html.slice(html.indexOf('const DAY_MS ='), html.indexOf('const calendarEl ='));
const { parseFeed, bookedDays } = new Function(`${reader}; return { parseFeed, bookedDays };`)();

try {
  const today = Math.floor(Date.now() / 86400000);
  bookedDays(parseFeed(fs.readFileSync(0, 'utf8')), today, today + 365);
} catch (error) {
  console.log(error.message);
  process.exitCode = 3;
}
