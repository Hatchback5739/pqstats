'use strict';
const REPO = 'https://github.com/Hatchback5739/pqstats';
const ON_TIME = 1, OPEN = 2; // bit flags set by build_site_data.py
const RECORDS_FROM = '2014-06-04'; // Parliament's API holds nothing usable before June 2014

const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const num = n => n.toLocaleString('en-GB');
const plural = (n, word) => `${num(n)} ${word}${n === 1 ? '' : 's'}`;
const percent = (a, b) => b ? Math.round(a / b * 100) : 0;
const longDate = iso => iso ? new Date(iso + 'T00:00:00Z').toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' }) : '';
const getJson = name => fetch(`data/site/${name}.json`, { cache: 'no-cache' }).then(r => { if (!r.ok) throw new Error(name); return r.json(); });
const param = k => new URLSearchParams(location.search).get(k);
const houseName = h => h === 2 ? 'Lords' : 'Commons';
const plain = s => String(s ?? '').normalize('NFD').replace(/[\u0300-\u036f’']/g, '').toLowerCase();

let meta, members, byId, deptById;
const toDay = iso => Math.round((Date.parse(iso) - Date.parse(meta.epoch)) / 864e5);
const toIso = day => new Date(Date.parse(meta.epoch) + day * 864e5).toISOString().slice(0, 10);
const todayIso = new Date().toISOString().slice(0, 10);

// ---------- shared pieces ----------
function layout() {
  const page = document.body.dataset.page;
  const links = [['index.html', 'Overview', 'home'], ['departments.html', 'Departments', 'departments department'],
    ['ministers.html', 'Ministers', 'ministers'], ['members.html', 'MPs and Lords', 'members member'], ['about.html', 'About', 'about']];
  $('#main').insertAdjacentHTML('beforebegin', `
    <a class="skip" href="#main">Skip to main content</a>
    <header><div class="wrap">
      <a class="brand" href="index.html">PQ Stats<small>Written parliamentary questions, unofficially tracked</small></a>
      <form class="finder" role="search" action="members.html">
        <input type="search" name="q" aria-label="Find an MP or Lord" placeholder="Find an MP or Lord" autocomplete="off">
        <button>Search</button><ul class="suggestions" hidden></ul>
      </form>
    </div></header>
    <nav aria-label="Main"><div class="wrap">${links.map(([href, text, pages]) =>
      `<a href="${href}"${pages.split(' ').includes(page) ? ' aria-current="page"' : ''}>${text}</a>`).join('')}</div></nav>`);
  $('#main').insertAdjacentHTML('afterend', `
    <footer><div class="wrap">
      <p>Last updated: <span data-updated>…</span></p>
      <p><a href="about.html">About this site</a> · <a href="${REPO}">Source code on GitHub</a></p>
      <p>Unofficial site, not connected to UK Parliament. Contains Parliamentary information licensed under the Open Parliament Licence v3.0.</p>
    </div></footer>`);
}

const deptLink = id => deptById.has(id) ? `<a href="department.html?id=${id}">${esc(deptById.get(id).name)}</a>` : 'Unknown';
function memberLink(id) {
  const m = byId.get(id);
  if (!m) return 'Unknown';
  return id > 0 ? `<a href="member.html?id=${id}">${esc(m.name)}</a>` : esc(m.name);
}
const describe = m => esc([m.party, m.house === 1 ? m.seat : null].filter(Boolean).join(', ') || houseName(m.house));
const bar = pct => `<div class="bar"><i><b style="width:${pct}%"></b></i><span>${pct}%</span></div>`;

// columns: [heading, row => html, css class]
function table(caption, columns, rows, empty = 'No questions match.') {
  if (!rows.length) return `<p class="empty">${empty}</p>`;
  const cls = c => c[2] ? ` class="${c[2]}"` : '';
  return `<div class="scroll" tabindex="0" role="region" aria-label="${esc(caption)}"><table>
    <thead><tr>${columns.map(c => `<th scope="col"${cls(c)}>${c[0]}</th>`).join('')}</tr></thead>
    <tbody>${rows.map((r, i) => `<tr>${columns.map(c => `<td${cls(c)}>${c[1](r, i)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
}

const favourites = {
  get() { try { return JSON.parse(localStorage.getItem('favourites')) || []; } catch { return []; } },
  toggle(id) {
    const now = this.get(), next = now.includes(id) ? now.filter(x => x !== id) : [...now, id];
    try { localStorage.setItem('favourites', JSON.stringify(next)); } catch { /* storage blocked: the star just won't stick */ }
  },
};
function star(id, big) {
  const on = favourites.get().includes(id), name = esc(deptById.get(id).name);
  return `<button type="button" class="star${big ? ' big' : ''}" data-star="${id}" aria-pressed="${on}" aria-label="Favourite: ${name}">${on ? '★' : '☆'}${big ? (on ? ' Favourite' : ' Add to favourites') : ''}</button>`;
}
document.addEventListener('click', e => {
  const b = e.target.closest('[data-star]');
  if (!b) return;
  favourites.toggle(+b.dataset.star);
  const holder = document.createElement('div');
  holder.innerHTML = star(+b.dataset.star, b.classList.contains('big'));
  const fresh = holder.firstChild;
  b.replaceWith(fresh);
  fresh.focus();
});

// Groups question indexes and totals them: Map key -> {id, total, onTime}
function tally(q, column, keep) {
  const out = new Map();
  for (let i = 0; i < q.t.length; i++) {
    if (!keep(i) || !q[column][i]) continue;
    const id = q[column][i];
    let s = out.get(id);
    if (!s) out.set(id, s = { id, total: 0, onTime: 0 });
    s.total++;
    s.onTime += q.f[i] & ON_TIME;
  }
  return [...out.values()];
}
const byRate = (a, b) => b.onTime / b.total - a.onTime / a.total || b.total - a.total;
const byTotal = (a, b) => b.total - a.total;
const answeredThisSession = q => { const s = toDay(meta.session_start); return i => q.a[i] !== null && q.a[i] >= s; };
// Others answer too (e.g. the Church Commissioners). Anyone whose posts haven't been checked yet stays in.
const isMinister = s => { const m = byId.get(s.id); return m.office === 'Minister' || !m.posts_known; };

const rank = ['Rank', (r, i) => i + 1, 'num'];
const answeredCol = ['Answered', r => num(r.total), 'num'];
const rateCol = ['On time', r => bar(percent(r.onTime, r.total)), 'bar-cell'];

function searchMembers(text) {
  const words = plain(text).split(/\s+/).filter(Boolean);
  if (!words.length) return [];
  return members.filter(m => m.id > 0 && words.every(w => m.key.includes(w)))
    .sort((a, b) => b.current - a.current || plain(b.name).includes(plain(text)) - plain(a.name).includes(plain(text)));
}
function headerSearch() {
  const input = $('.finder input'), list = $('.suggestions');
  input.addEventListener('input', () => {
    const found = searchMembers(input.value).slice(0, 7);
    list.hidden = !found.length;
    list.innerHTML = found.map(m => `<li><a href="member.html?id=${m.id}">${esc(m.name)}<small>${describe(m)}</small></a></li>`).join('');
  });
  $('.finder').addEventListener('keydown', e => {
    if (e.key === 'Escape') { list.hidden = true; input.focus(); }
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp' || list.hidden) return;
    const stops = [input, ...list.querySelectorAll('a')];
    e.preventDefault();
    stops[Math.max(0, Math.min(stops.length - 1, stops.indexOf(document.activeElement) + (e.key === 'ArrowDown' ? 1 : -1)))].focus();
  });
  document.addEventListener('click', e => { if (!e.target.closest('.finder')) list.hidden = true; });
}
function fillDepartments(select) {
  select.insertAdjacentHTML('beforeend', meta.depts.map(d => `<option value="${d.id}">${esc(d.name)}</option>`).join(''));
}

// ---------- pages ----------
const pages = {
  async home() {
    const q = await getJson('questions');
    const now = Date.parse(todayIso), iso = days => new Date(now - days * 864e5).toISOString().slice(0, 10);
    const from = $('#from'), to = $('#to'), dept = $('#dept'), holidays = new Set(meta.holidays);
    from.value = iso(7); to.value = iso(1);
    fillDepartments(dept);

    const mine = favourites.get().filter(id => deptById.has(id));
    if (mine.length) {
      const all = new Map(tally(q, 'd', answeredThisSession(q)).map(s => [s.id, s]));
      $('#favourites').hidden = false;
      $('#favourite-cards').innerHTML = mine.map(id => {
        const s = all.get(id);
        return `<div class="card">${deptLink(id)}<strong>${s ? percent(s.onTime, s.total) + '%' : '-'}</strong><small>${s ? `on time, of ${num(s.total)} answered this session` : 'No answers this session'}</small></div>`;
      }).join('');
    }

    const calendar = new FullCalendar.Calendar($('#calendar'), { initialView: 'dayGridMonth', firstDay: 1, height: 'auto', locale: 'en-gb', buttonText: { today: 'Today' } });
    calendar.render();

    function workingDays(a, b) {
      let n = 0;
      for (let d = a; d <= b; d++) {
        const day = toIso(d), week = new Date(day).getUTCDay();
        if (week && week !== 6 && !holidays.has(day)) n++;
      }
      return n;
    }
    function render() {
      if (!from.value || !to.value) return;
      const a = toDay(from.value), b = toDay(to.value), d = +dept.value;
      const keep = i => q.a[i] !== null && q.a[i] >= a && q.a[i] <= b && (!d || q.d[i] === d);
      $('#dept-table').innerHTML = table('Answered on time, by department', [['Department', r => deptLink(r.id)], answeredCol, rateCol],
        tally(q, 'd', keep).sort(byRate), 'No questions were answered in these dates.');
      $('#minister-table').innerHTML = table('Ministers answering most', [['Minister', r => memberLink(r.id)], answeredCol, rateCol],
        tally(q, 'm', keep).filter(isMinister).sort(byTotal).slice(0, 15), 'No questions were answered in these dates.');
      const days = workingDays(a, b);
      $('#mp-table').innerHTML = table('Members asking most', [['Member', r => `${memberLink(r.id)}<small>${esc(byId.get(r.id)?.party)}</small>`],
        ['Questions', r => num(r.total), 'num'], ['Per working day', r => days ? (r.total / days).toFixed(1) : '-', 'num']],
        tally(q, 'p', keep).sort(byTotal).slice(0, 15), 'No questions were answered in these dates.');

      const due = new Map();
      for (let i = 0; i < q.t.length; i++) {
        if (q.f[i] & OPEN && q.u[i] !== null && (!d || q.d[i] === d)) due.set(q.u[i], (due.get(q.u[i]) || 0) + 1);
      }
      calendar.removeAllEvents();
      calendar.addEventSource([...due].map(([day, n]) => ({ title: `${n} due`, start: toIso(day) })));
    }
    $('#this-session').addEventListener('click', () => { from.value = meta.session_start; to.value = iso(1); render(); });
    [from, to, dept].forEach(el => el.addEventListener('change', render));
    render();
  },

  async departments() {
    const q = await getJson('questions');
    const all = tally(q, 'd', answeredThisSession(q)).sort(byRate);
    const minimum = $('#minimum');
    function render() {
      const shown = all.filter(s => s.total >= +minimum.value), hidden = all.length - shown.length;
      $('#hidden-note').textContent = hidden ? `${plural(hidden, 'department')} hidden for answering fewer than ${minimum.value} questions.` : `Showing all ${all.length} departments.`;
      $('#table').innerHTML = table('Department league table', [rank, ['Department', r => deptLink(r.id) + replacedNote(deptById.get(r.id))], answeredCol, rateCol,
        ['<abbr title="Favourite">★</abbr>', r => star(r.id)]], shown, 'No departments have answered this many questions.');
    }
    const replacedNote = d => d?.became.length ? `<small>Replaced by ${d.became.map(id => esc(deptById.get(id).name)).join(', ')}</small>` : '';
    minimum.addEventListener('change', render);
    render();
  },

  async department() {
    const id = +param('id'), d = deptById.get(id);
    if (!d) return missing('Department not found', 'departments.html', 'See all departments');
    document.title = `${d.name} - PQ Stats`;
    const q = await getJson('questions');
    const session = answeredThisSession(q), today = toDay(todayIso), start = toDay(meta.session_start);
    const league = tally(q, 'd', session).filter(s => s.total >= 200).sort(byRate);
    const mine = tally(q, 'd', i => q.d[i] === id && session(i))[0] || { total: 0, onTime: 0 };
    const place = league.findIndex(s => s.id === id);
    let open = 0, overdue = 0;
    const months = new Map();
    for (let i = 0; i < q.t.length; i++) {
      if (q.d[i] !== id) continue;
      if (q.f[i] & OPEN) { open++; if (q.u[i] !== null && q.u[i] < today) overdue++; }
      if (q.a[i] === null) continue;
      const key = toIso(q.a[i]).slice(0, 7);
      if (key < meta.data_from.slice(0, 7) || key === meta.data_from.slice(0, 7) && meta.data_from.slice(8) > '07') continue; // skip a part month
      const m = months.get(key) || { key, total: 0, onTime: 0 };
      m.total++; m.onTime += q.f[i] & ON_TIME; months.set(key, m);
    }
    const related = (ids, text) => ids.length ? `<p>${text} ${ids.map(deptLink).join(', ')}.</p>` : '';
    const card = (value, text) => `<div class="card"><strong>${value}</strong>${text}</div>`;
    $('#content').innerHTML = `
      <div class="title-row"><h1>${esc(d.name)}</h1>${star(id, true)}</div>
      ${related(d.became, 'This department has been replaced. Its work moved to:')}
      ${related(d.was, 'This department took on work from:')}
      <h2>This session</h2>
      <div class="cards">
        ${card(mine.total ? percent(mine.onTime, mine.total) + '%' : '-', 'answered on time')}
        ${card(num(mine.total), 'questions answered')}
        ${card(num(open), `waiting for an answer, ${num(overdue)} overdue`)}
        ${place >= 0 ? card(`${place + 1} of ${league.length}`, 'in the <a href="departments.html">league table</a>') : card('-', 'Not ranked: fewer than 200 answers')}
      </div>
      <h2>Answered on time, by month</h2>
      ${table('Answered on time, by month', [['Month', r => new Date(r.key + '-01').toLocaleDateString('en-GB', { month: 'long', year: 'numeric', timeZone: 'UTC' })], answeredCol, rateCol], [...months.values()].sort((a, b) => a.key < b.key ? 1 : -1), 'No questions answered yet.')}
      <div class="columns">
        <section><h2>Ministers answering most</h2>${table('Ministers answering most', [['Minister', r => memberLink(r.id)], answeredCol, rateCol], tally(q, 'm', i => q.d[i] === id && session(i)).filter(isMinister).sort(byTotal).slice(0, 10), 'No answers from ministers this session.')}</section>
        <section><h2>Members asking most</h2>${table('Members asking most', [['Member', r => `${memberLink(r.id)}<small>${esc(byId.get(r.id)?.party)}</small>`], ['Questions', r => num(r.total), 'num']], tally(q, 'p', i => q.d[i] === id && q.t[i] >= start).sort(byTotal).slice(0, 10), 'No questions this session.')}</section>
      </div>`;
  },

  async ministers() {
    const q = await getJson('questions'), session = answeredThisSession(q), dept = $('#dept');
    fillDepartments(dept);
    const render = () => {
      const d = +dept.value;
      $('#table').innerHTML = table('Minister league table', [rank, ['Minister', r => `${memberLink(r.id)}<small>${houseName(byId.get(r.id)?.house)}</small>`], answeredCol, rateCol],
        tally(q, 'm', i => session(i) && (!d || q.d[i] === d)).filter(isMinister).sort(byTotal), 'No answers from ministers this session.');
    };
    dept.addEventListener('change', render);
    render();
  },

  members() {
    const state = { house: +param('house') === 2 ? 2 : 1, rank: 'most' };
    const input = $('#q');
    // Time spent out of Parliament doesn't count, and nothing is known before the records begin
    const gapFrom = m => [m.last || '', m.since || '', RECORDS_FROM].sort()[2];
    const seated = m => m.party !== 'Sinn Féin'; // Sinn Féin MPs don't take their seats, so can't ask
    const lastText = m => m.last ? longDate(m.last) + (m.since > m.last ? ` (rejoined ${longDate(m.since)})` : '') : !m.last_known ? 'Not checked yet'
      : m.since > RECORDS_FROM ? `Never (joined ${longDate(m.since)})` : 'None since 2014';
    const byGap = (a, b) => gapFrom(a) < gapFrom(b) ? -1 : gapFrom(a) > gapFrom(b) ? 1 : (a.since || '') < (b.since || '') ? -1 : 1;
    const nameCol = ['Member', m => `${memberLink(m.id)}<small>${describe(m)}${seated(m) ? '' : ' (does not take their seat)'}${m.status && m.status !== 'Current Member' ? ` (${esc(m.status.toLowerCase())})` : ''}</small>`];
    function render() {
      document.querySelectorAll('[data-house]').forEach(b => b.setAttribute('aria-pressed', +b.dataset.house === state.house));
      document.querySelectorAll('[data-rank]').forEach(b => b.setAttribute('aria-pressed', b.dataset.rank === state.rank));
      const pool = members.filter(m => m.current && !m.office && m.house === state.house), known = pool.filter(m => m.last_known).sort(byGap);
      const waiting = pool.length - known.length, top = waiting ? null : known.find(seated), tied = known.filter(m => seated(m) && gapFrom(m) === RECORDS_FROM).length, word = state.house === 1 ? 'MP' : 'Lord';
      $('#longest').innerHTML = !top ? '' : `<div class="card h${state.house}">` + (tied > 1
        ? `${num(tied)} ${word}s have asked nothing since Parliament's online records begin in 2014<br><small>The longest serving is ${memberLink(top.id)}, who joined on ${longDate(top.since)}.</small>`
        : `${word} who has gone longest without asking<br>${memberLink(top.id)}<br><small>${describe(top)}. Last question: ${esc(lastText(top))}</small>`) + '</div>';
      const checking = state.rank !== 'most' && waiting ? `<p class="note">We are still looking up the last question for ${plural(waiting, 'member')}, so this order may change.</p>` : '';
      const rows = state.rank === 'gap' ? known : [...pool].sort(state.rank === 'most' ? (a, b) => b.asked - a.asked || byGap(b, a) : (a, b) => a.asked - b.asked || byGap(a, b));
      const none = pool.filter(m => !m.asked).length;
      $('#table').innerHTML = checking + (state.rank === 'least' ? `<p class="note">${num(none)} of ${num(pool.length)} have asked nothing this session. Ties are ordered by how long ago they last asked.</p>` : '')
        + table('Member rankings', [rank, nameCol, ['Questions this session', m => num(m.asked), 'num'], ['Last question', lastText]], rows.slice(0, 50));
    }
    function search() {
      const text = input.value.trim(), found = searchMembers(text);
      $('#leagues').hidden = !!text;
      $('#results').innerHTML = !text ? '' : `<p>${plural(found.length, 'result')}${found.length > 50 ? ', showing the first 50' : ''}</p>` + (found.length ? table('Search results',
        [['Member', m => `${memberLink(m.id)}<small>${describe(m)}</small>`], ['House', m => houseName(m.house) + (m.current ? '' : ' (former)')], ['Questions this session', m => num(m.asked), 'num']], found.slice(0, 50)) : '');
      history.replaceState(null, '', text ? `?q=${encodeURIComponent(text)}` : location.pathname);
    }
    $('#leagues').addEventListener('click', e => {
      const b = e.target.closest('button');
      if (!b) return;
      if (b.dataset.house) state.house = +b.dataset.house; else if (b.dataset.rank) state.rank = b.dataset.rank;
      render();
    });
    input.addEventListener('input', search);
    render();
    if (param('q')) { input.value = param('q'); search(); }
  },

  member() {
    const m = byId.get(+param('id'));
    if (!m || m.id < 1) return missing('Member not found', 'members.html', 'Search MPs and Lords');
    document.title = `${m.name} - PQ Stats`;
    const h = m.house, max = m.depts[0]?.[1] || 1;
    const last = m.last ? longDate(m.last) : m.last_known ? 'None on record' : 'Not checked yet';
    $('#content').innerHTML = `
      <div class="profile">
        <div class="photo" aria-hidden="true">${esc(m.name.replace(/^.*\s/, '')[0])}</div>
        <div><span class="tag h${h}">${m.current ? '' : 'Former member, '}${houseName(h)}</span>
          <h1>${esc(m.name)}</h1><p>${esc([m.party, m.seat].filter(Boolean).join(', '))}</p>
          ${m.office ? `<p>${m.office === 'Minister' ? 'Has been a minister' : 'Has been Speaker or a deputy speaker'} this session, so is left out of the rankings.</p>` : ''}
          <p><a href="https://members.parliament.uk/member/${m.id}/writtenquestions">See their questions on Parliament's website</a></p></div>
      </div>
      <h2>This session</h2>
      <div class="cards">
        <div class="card h${h}"><strong>${num(m.asked)}</strong>${m.asked === 1 ? 'question' : 'questions'} asked</div>
        <div class="card h${h}"><strong>${m.depts.length}</strong>${m.depts.length === 1 ? 'department' : 'departments'} questioned</div>
        <div class="card h${h}"><strong style="font-size:1.25rem">${last}</strong>last question</div>
        ${m.answered ? `<div class="card h${h}"><strong>${num(m.answered)}</strong>questions answered, ${percent(m.on_time, m.answered)}% on time</div>` : ''}
      </div>
      <h2>Questions by department</h2>
      ${table('Questions by department', [['Department', r => deptLink(r[0])], ['Questions', r => `<div class="bar"><i><b style="width:${r[1] / max * 100}%"></b></i><span>${num(r[1])}</span></div>`, 'bar-cell']], m.depts, 'No questions asked this session.')}
      <p class="note">Portrait: UK Parliament, <a href="https://creativecommons.org/licenses/by/3.0/">CC BY 3.0</a>.</p>`;
    const img = new Image();
    img.alt = '';
    img.onload = () => $('.photo').replaceChildren(img);
    img.src = `https://members-api.parliament.uk/api/Members/${m.id}/Thumbnail`;
  },

  about() {},
};

function missing(title, href, text) {
  $('#content').innerHTML = `<h1>${title}</h1><p><a href="${href}">${text}</a></p>`;
}

async function start() {
  layout();
  try {
    [meta, members] = await Promise.all([getJson('meta'), getJson('members')]);
    byId = new Map(members.map(m => [m.id, m]));
    deptById = new Map(meta.depts.map(d => [d.id, d]));
    members.forEach(m => { m.key = plain(`${m.name} ${m.party ?? ''} ${m.house === 1 ? m.seat ?? '' : ''}`); });
    const fill = (name, text) => document.querySelectorAll(`[data-${name}]`).forEach(el => { el.textContent = text; });
    fill('updated', `${longDate(meta.last_updated.slice(0, 10))}, ${meta.last_updated.slice(11)}`);
    fill('session', `this session, since ${longDate(meta.session_start)}`);
    fill('start', longDate(meta.session_start));
    fill('from', longDate(meta.data_from));
    headerSearch();
    await pages[document.body.dataset.page]();
  } catch (error) {
    console.error(error);
    $('#main').insertAdjacentHTML('afterbegin', '<p class="empty" role="alert">The data could not be loaded. Please try again later.</p>');
  }
}
start();
