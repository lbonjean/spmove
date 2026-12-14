// This isolated page relays an authorization code, never an access/refresh token.
// It loads without a SWA role so an external redirect can land without a cookie.
// The same-origin POST still requires the operator's verified website session.
(async () => {
  const fragment = location.hash.slice(1);
  // Remove the authorization response before any network call or error display.
  history.replaceState(null, '', location.pathname);
  const status = document.getElementById('status');
  try {
    const side = /^\/auth\/(source|destination)\/callback$/.exec(location.pathname)?.[1];
    const params = new URLSearchParams(fragment);
    const allowed = new Set(['state', 'code', 'error', 'error_description', 'error_uri', 'client_info', 'session_state']);
    if (!side || fragment.length > 20000 || [...params.keys()].some(key => !allowed.has(key))
        || [...params.keys()].some(key => params.getAll(key).length !== 1)
        || !/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(params.get('state') || '')
        || Boolean(params.get('code')) === Boolean(params.get('error'))) {
      throw new Error();
    }
    const body = {state: params.get('state')};
    if (params.get('error')) body.error = params.get('error');
    else body.code = params.get('code');
    const response = await fetch('/api/operator/session/' + side + '/callback', {
      method: 'POST', credentials: 'same-origin', cache: 'no-store', redirect: 'error',
      referrerPolicy: 'no-referrer', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body)
    });
    if (!response.ok) throw new Error();
    const result = await response.json();
    const target = new URL(result.redirect, location.origin);
    if (target.origin !== location.origin || target.pathname !== '/' || target.hash) throw new Error();
    location.replace(target.href);
  } catch {
    // Never echo provider messages, callback parameters, codes or tokens.
    status.textContent = 'Aanmelden kon niet worden afgerond. Keer terug naar de app en start de aanmelding opnieuw.';
  }
})();
