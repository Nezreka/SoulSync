# Glossary

Terms as they are used in this codebase. No implementation detail.

**Catalog** — the set of translations for one language, split into namespaces.
A catalog is a translation artifact, not a runtime object.

**Namespace** — a named slice of a catalog that maps to one domain of the product
(`settings`, `library`, `player`). One namespace is one file.

**Key** — the stable, semantic identifier a string is looked up by
(`settings.appearance.language.title`). A key is never English prose.

**Source locale** — English. Every key exists in it; it is the only locale a
contributor must write.

**Fallback** — what is shown when a key has no translation in the active language:
the source-locale string. Never the key itself.

**Instance pack** — translations for one language supplied by an administrator,
applying to everyone on the instance who selects that language.

**Personal pack** — translations for one language supplied by a profile, applying
to that profile only.

**Profile language** — the language a profile has chosen, stored on the server so
it follows the person across devices.

**Shell** — the server-rendered page frame (`index.html` plus the legacy JS files)
that hosts the React app and draws the sidebar and header.
