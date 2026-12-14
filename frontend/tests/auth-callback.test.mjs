import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import {runInNewContext} from 'node:vm';

const script = readFileSync(new URL('../public/auth-callback.js', import.meta.url), 'utf8');
const config = JSON.parse(readFileSync(new URL('../public/staticwebapp.config.json', import.meta.url), 'utf8'));
const state = '00000000-0000-4000-8000-000000000001';

async function callback({side = 'source', fragment = `state=${state}&code=private-code-fixture`, ok = true,
                         redirect = '/?source=https%3A%2F%2Fsrc.sharepoint.com%2Fsites%2Fnew'} = {}) {
  const events = [], status = {textContent: ''};
  const location = {pathname: `/auth/${side}/callback`, origin: 'https://operator.test', hash: '#' + fragment,
    replace: url => events.push({type: 'redirect', url})};
  await runInNewContext(script, {
    URL, URLSearchParams, location,
    history: {replaceState: (_state, _title, url) => {events.push({type: 'scrub', url}); location.hash = '';}},
    document: {getElementById: () => status},
    // No browser storage, console, provider fetch or MSAL is available to this page.
    fetch: async (url, options) => {
      assert.equal(location.hash, '', 'the authorization response must already be removed');
      events.push({type: 'post', url, options});
      return {ok, json: async () => ({redirect})};
    }
  });
  return {events, status};
}

test('external return lands on static content while API POST requires a current operator session', () => {
  for (const side of ['source', 'destination']) {
    const route = config.routes.find(route => route.route === `/auth/${side}/callback`);
    assert.equal(route.rewrite, '/auth-callback.html');
    assert.deepEqual(route.methods, ['GET']);
    assert.equal(route.headers['Cache-Control'], 'no-store');
    assert.equal(route.headers['Referrer-Policy'], 'no-referrer');
    assert.match(route.headers['Content-Security-Policy'], /frame-ancestors 'none'/);
    assert.match(route.headers['Content-Security-Policy'], /connect-src 'self'/);
  }
  const operator = config.routes.find(route => route.route === '/api/operator/*');
  assert.deepEqual(operator.allowedRoles, ['spmoveoperator']);
  assert.ok(operator.methods.includes('POST'));
  assert.equal(config.routes.some(route => route.route.startsWith('/api/operator/session/')), false);
});

test('administrative GET precedes operator routes and role assignment has no public API exception', () => {
  assert.equal(config.auth.rolesSource, '/api/roles');
  const admin = config.routes.find(route => route.route === '/api/operator/all-jobs' && route.methods.includes('GET'));
  const operator = config.routes.find(route => route.route === '/api/operator/*');
  const other = config.routes.find(route => route.route === '/api/*');
  assert.deepEqual(admin.allowedRoles, ['spmoveadministrator']);
  assert.deepEqual(admin.methods, ['GET']);
  assert.ok(config.routes.indexOf(admin) < config.routes.indexOf(operator));
  assert.ok(config.routes.indexOf(operator) < config.routes.indexOf(other));
  assert.equal(other.statusCode, 404);
  assert.equal(config.routes.some(route => route.route === config.auth.rolesSource), false);
  assert.deepEqual(config.auth.identityProviders.azureActiveDirectory.login.loginParameters, ['prompt=select_account']);
});

test('both sides scrub the URL before relaying only a code and state to an authenticated same-origin POST', async () => {
  for (const side of ['source', 'destination']) {
    const {events} = await callback({side, fragment: `state=${state}&code=private-code-fixture&client_info=ignored&session_state=ignored`});
    assert.deepEqual(events.map(event => event.type), ['scrub', 'post', 'redirect']);
    const request = events[1];
    assert.equal(request.url, `/api/operator/session/${side}/callback`);
    assert.equal(request.options.method, 'POST');
    assert.equal(request.options.credentials, 'same-origin');
    assert.equal(request.options.redirect, 'error');
    assert.equal(request.options.referrerPolicy, 'no-referrer');
    assert.equal(request.options.cache, 'no-store');
    assert.deepEqual(JSON.parse(request.options.body), {state, code: 'private-code-fixture'});
    assert.equal(events[2].url.includes('private-code-fixture'), false);
  }
});

test('malformed, duplicate, oversized and token responses are scrubbed and never forwarded', async () => {
  for (const fragment of ['', `state=${state}`, 'state=invalid&code=fixture',
    `state=${state}&code=fixture&state=${state}`, `state=${state}&code=fixture&code=duplicate`,
    `state=${state}&code=fixture&error=access_denied`, `state=${state}&code=fixture&access_token=token-fixture`,
    `state=${state}&id_token=token-fixture`, `state=${state}&code=${'x'.repeat(20001)}`]) {
    const {events, status} = await callback({fragment});
    assert.deepEqual(events.map(event => event.type), ['scrub']);
    assert.match(status.textContent, /start de aanmelding opnieuw/);
    assert.equal(status.textContent.includes('token-fixture'), false);
    assert.equal(status.textContent.includes('code='), false);
  }
  assert.deepEqual((await callback({side: 'foreign'})).events.map(event => event.type), ['scrub']);
});

test('denied consent forwards no provider description and returns no credential diagnostics', async () => {
  const {events, status} = await callback({fragment: `state=${state}&error=access_denied&error_description=private-provider-fixture`, ok: false});
  assert.deepEqual(JSON.parse(events[1].options.body), {state, error: 'access_denied'});
  assert.equal(status.textContent.includes('private-provider-fixture'), false);
  assert.equal(events.some(event => event.type === 'redirect'), false);
});

test('an absent SWA session leaves a safe restart message without a login redirect or parameter persistence', async () => {
  const {events, status} = await callback({ok: false});
  assert.deepEqual(events.map(event => event.type), ['scrub', 'post']);
  assert.match(status.textContent, /start de aanmelding opnieuw/);
});

test('a response cannot redirect the browser outside the application', async () => {
  for (const redirect of ['https://foreign.test/', '//foreign.test/', '/other', '/#private-token']) {
    const {events, status} = await callback({redirect});
    assert.equal(events.some(event => event.type === 'redirect'), false);
    assert.match(status.textContent, /start de aanmelding opnieuw/);
  }
});
