/* Shell translations for the legacy JS files.
 *
 * The server already resolved the catalogs for this request (core/i18n.py), and
 * the script before this one put them in window.__I18N__, so nothing here fetches
 * or waits: the first paint is already in the right language. React uses react-i18next over the same
 * files — this bridge exists only for the legacy scripts in webui/static.
 */
(function () {
  'use strict';

  var payload = window.__I18N__ || { language: 'en', resources: {} };
  var resources = payload.resources || {};
  var language = payload.language || 'en';

  function walk(tree, path) {
    var node = tree;
    for (var i = 0; i < path.length; i++) {
      if (!node || typeof node !== 'object' || !(path[i] in node)) return undefined;
      node = node[path[i]];
    }
    return typeof node === 'string' ? node : undefined;
  }

  function resolve(key) {
    var ns = 'common';
    var path = String(key);
    var colon = path.indexOf(':');
    if (colon > 0) {
      ns = path.slice(0, colon);
      path = path.slice(colon + 1);
      return walk(resources[ns], path.split('.'));
    }
    return walk(resources, path.split('.'));
  }

  /** window.t('nav.library.title') or window.t('settings.page.title', { name: 'x' }) */
function fill(text, params) {
  if (!params || !text) return text;
  return text.replace(/\{\{?\s*(\w+)\s*\}?\}/g, function (match, name) {
    return Object.prototype.hasOwnProperty.call(params, name) ? params[name] : match;
  });
}

window.__t = window.__t || function (key, fallback, params) {
  if (typeof window.t !== 'function') return fill(fallback, params);
  var value = window.t(key, params);
  // A partial pack leaves the key translated but the sentence missing: the
  // fallback still has to take its values, or the page shows "{{size}} GB free".
  return !value || value === key ? fill(fallback, params) : value;
};

  window.t = function (key, params) {
    var value = resolve(key);
    if (value === undefined) return String(key);
    if (params) {
      value = value.replace(/\{\{?\s*(\w+)\s*\}?\}/g, function (match, name) {
        return Object.prototype.hasOwnProperty.call(params, name) ? params[name] : match;
      });
    }
    return value;
  };

  window.SoulSyncLang = {
    get language() { return language; },
    namespaces: payload.namespaces || [],
    t: window.t,
  };
})();