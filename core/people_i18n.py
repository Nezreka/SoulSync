"""The words the People tab's server side prints: the permission catalogue
(every category, row, group heading and mode label) and its refusal messages,
read in the language of the current request.

Same boundary shape as ``core/settings_i18n.py``: the catalogue itself stays
English inside ``core/permissions.py`` (one catalogue, read by the policy
engine, the tests and the sync code), and the response the API hands the page
is relabelled on a copy, so nothing cached or stored changes language.
"""

from __future__ import annotations

from typing import Any, Dict

from core.settings_i18n import text

PREFIX = 'settings.server.people.'

#: the English mood words that are prose rather than ids: only these become keys
MODE_WORDS = ('Auto-approve', 'Require approval', 'Requests off', 'Follow only')

#: a refusal message a person actually reads, mapped to its catalog leaf
ERROR_KEYS: Dict[str, str] = {
    'The main admin profile stays an admin.': 'ownerAdmin',
    'SoulSync needs at least one admin.': 'lastAdmin',
    'Admins can use everything; there\'s nothing to set.': 'adminProfile',
    'No template to start from.': 'noTemplateStart',
    'No such template.': 'noTemplate',
    'No such template to copy.': 'noTemplateCopy',
    'A template needs a name (60 characters at most).': 'nameRequired',
    'There\'s already a template called that.': 'duplicateName',
    'New people start on this template. Pick another one for them first.': 'signupTemplateInUse',
    'Pick another template to move them to.': 'reassignTarget',
    'Couldn\'t delete it.': 'notDeleted',
    'Couldn\'t read permissions right now. Try again in a moment.': 'unavailable',
    'The body is a JSON object.': 'bodyNotObject',
}


def _slug(value: str) -> str:
    """A catalog path segment: lowercase, anything not a letter or digit -> `_`."""
    out = ''.join(ch if ch.isalnum() else '_' for ch in str(value)).strip('_')
    return out.lower() or 'x'


def _t(key: str, fallback: str, lang: str | None = None) -> str:
    return text(PREFIX + key, fallback, lang=lang)


def error_message(message: str, lang: str | None = None) -> str:
    """The translated refusal for a known English message; anything else as it came."""
    leaf = ERROR_KEYS.get(message)
    if not leaf:
        return message
    return _t('errors.' + leaf, message, lang)


def localize_catalogue(payload: Dict[str, Any], lang: str | None = None) -> Dict[str, Any]:
    """A copy of the catalogue payload with labels, help lines, groups and mode
    words in `lang` (None = the request's language). Ids and values never change."""
    out = dict(payload)
    categories = []
    for cat in payload.get('categories') or []:
        copy = dict(cat)
        cid = _slug(cat.get('id') or '')
        if cat.get('label'):
            copy['label'] = _t('cats.%s.label' % cid, cat['label'], lang)
        if cat.get('help'):
            copy['help'] = _t('cats.%s.help' % cid, cat['help'], lang)
        categories.append(copy)
    out['categories'] = categories

    rows = []
    for row in payload.get('rows') or []:
        copy = dict(row)
        rid = _slug(str(row.get('id') or '').replace('.', '_'))
        if row.get('label'):
            copy['label'] = _t('rows.%s.label' % rid, row['label'], lang)
        if row.get('help'):
            copy['help'] = _t('rows.%s.help' % rid, row['help'], lang)
        if row.get('group'):
            copy['group'] = _t('groups.%s' % _slug(row['group']), row['group'], lang)
        labels = row.get('value_labels')
        if isinstance(labels, dict) and labels:
            words = {}
            for key, word in labels.items():
                if word in MODE_WORDS and isinstance(word, str):
                    if str(row.get('id')) == 'podcasts.get':
                        words[key] = _t('rowValues.podcasts_get.%s' % _slug(key), word, lang)
                    else:
                        words[key] = _t('modes.%s' % _slug(key), word, lang)
                elif word == 'Any':
                    words[key] = _t('ratingAny', word, lang)
                else:
                    words[key] = word
            copy['value_labels'] = words
        rows.append(copy)
    out['rows'] = rows
    return out


__all__ = ['localize_catalogue', 'error_message', 'ERROR_KEYS', 'MODE_WORDS']
