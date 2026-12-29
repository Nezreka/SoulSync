// the page before a server is open. everything it shows comes from main.ts.
const soulsync = window.soulsyncDesktop;
const $ = (id) => document.getElementById(id);
const mb = (bytes) => `${Math.round(bytes / 1e6)} MB`;
let trust = null;

function draw(state) {
  const { view, words, detail, share, cert } = state.start;
  for (const name of ['choose', 'busy', 'failed']) $(name).hidden = name !== view;
  if (view === 'busy') {
    $('busy-words').textContent = words;
    $('busy-detail').textContent = detail || '';
    $('bar').classList.toggle('unknown', share === undefined);
    $('bar').firstElementChild.style.width = share === undefined ? '' : `${Math.round(share * 100)}%`;
    return;
  }
  if (view === 'failed') {
    $('failed-words').textContent = words;
    $('failed-detail').textContent = detail || '';
    $('log').hidden = !detail;
    trust = cert || null;
    $('trust').hidden = !cert;
    $('print').textContent = cert ? `Its fingerprint: ${cert.print}` : '';
    return;
  }
  const { here, servers } = state;
  $('here').hidden = $('or').hidden = !here.possible;
  $('here-title').textContent = here.on ? 'Open the SoulSync on this computer' : 'Run SoulSync on this computer';
  $('here-sub').textContent = here.on
    ? 'Your library, settings and playlists are still here.'
    : `Nothing else to install. ${here.size ? `It downloads ${mb(here.size)} once${here.later ? `, and ${mb(here.later)} of pictures while it already runs` : ""}.` : ""}`;
  $('address-label').textContent = servers.length ? 'Open another one' : 'Open the SoulSync you have';
  $('servers').replaceChildren(
    ...servers.map((server) => {
      const row = document.createElement('li');
      const open = Object.assign(document.createElement('button'), { type: 'button', className: 'card' });
      const title = Object.assign(document.createElement('span'), { className: 'title', textContent: server.name });
      const sub = Object.assign(document.createElement('span'), { className: 'sub', textContent: server.home });
      open.append(title, sub);
      open.onclick = () => soulsync.call('open', server.id);
      const forget = Object.assign(document.createElement('button'), {
        type: 'button',
        className: 'forget',
        textContent: '×',
        title: `Forget ${server.name}`,
      });
      forget.setAttribute('aria-label', `Forget ${server.name}`);
      forget.onclick = () => soulsync.call('forget', server.id);
      row.append(open, forget);
      return row;
    }),
  );
}

$('find').addEventListener('submit', async (event) => {
  event.preventDefault();
  const button = event.target.querySelector('button[type=submit]');
  button.disabled = true;
  $('answer').textContent = '';
  const said = await soulsync.call('find', $('address').value).catch(() => null);
  button.disabled = false;
  if (!said || said.ok) return;
  $('answer').textContent = said.words;
  if (!said.cert) return;
  const typed = $('address').value;
  $('answer').append(' ');
  const yes = Object.assign(document.createElement('button'), { type: 'button', className: 'quiet', textContent: 'Trust it' });
  yes.title = said.cert.print;
  yes.onclick = async () => {
    await soulsync.call('trust', `${said.cert.host}\n${said.cert.print}`);
    $('address').value = typed;
    $('find').requestSubmit();
  };
  $('answer').append(yes);
});

$('here').addEventListener('click', () => soulsync.call('here'));
$('log').addEventListener('click', () => soulsync.call('folder', 'log'));
$('trust').addEventListener('click', async () => {
  if (!trust) return;
  await soulsync.call('trust', `${trust.host}\n${trust.print}`);
  await soulsync.call('again');
});
for (const button of document.querySelectorAll('[data-do]')) button.addEventListener('click', () => soulsync.call(button.dataset.do));

soulsync.onState(draw);
soulsync.call('state').then(draw);
