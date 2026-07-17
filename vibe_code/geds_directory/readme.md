# A more readable GEDS directory

## Background

The GEDS directory (https://geds-sage.gc.ca/en/GEDS?pgid=002) is a public repository of public servants across Canada. This directory can be used to locate specific people, teams, or to figure out the chain of command. 

## Project Requirements

1) Using the GEDS directory as a source of truth, create a more visually appealing project that can be hosted on the cloud for users to access. 
2) The user should be able to search by department and team by keywords (i.e., data science). 

3) The user should be able to search for positions by keywords as well. 

4) The project should be deployable locally so that I can share it with others. We can use an artifact for now. 

---

## What this is

A proof of concept aimed at requirements 2–4. It's a **personal** directory rather than a
government-wide browser: you pin the teams you care about, the page opens to them, and search is
how you *add* a team — not how you start every visit.

- Press <kbd>/</kbd> or <kbd>⌘K</kbd> to search. Results appear as you type across three
  sections — **Teams**, **Positions**, **People**.
- <kbd>↑↓</kbd> move · <kbd>↵</kbd> open · <kbd>⌘↵</kbd> pin · <kbd>esc</kbd> close.
- Pinned teams persist in `localStorage`.

Everything is inlined into one file, so `geds.html` works over `file://` — you can send it to
someone and they can double-click it.

## Scope of this PoC

Scoped to **3 departments** — Statistics Canada, Public Health Agency of Canada, and Canada
Border Services Agency — giving 12,353 people in a ~280KB page that loads instantly. The full
196k-person dataset uses the same pipeline and measures ~3.9MB; that step is deferred until the
interface is settled.

## Build

```bash
python3 build.py              # fetch the live export, then build geds.html
python3 build.py --use-cache  # rebuild from cache/ — no network needed
open geds.html
```

Python 3 standard library only; no dependencies.

## A trap worth knowing about

The download URL published on open.canada.ca is **dead**, and the obvious fallback silently
serves **six-year-old data**:

| URL | Reality |
|---|---|
| `api.geds-sage.gc.ca/GEDS20/dist/opendata/gedsOpenData.zip` | 404 — and this is the catalogued one |
| `geds-sage.gc.ca/GEDS20/dist/opendata/gedsOpenData.zip` | 200 OK, frozen at 2020-10-11 |
| `new.geds-sage.gc.ca/GEDS20/dist/opendata/gedsOpenData.zip` | 200 OK, current — **the one we use** |

The middle URL answers with a healthy 200 and a well-formed 44-column CSV, so a build can "work"
and ship 2020 data without a word. `build.py` therefore pins the hostname and aborts if the
source's `Last-Modified` is older than 14 days or missing. The footer shows the **source's**
publication date, not the build date.

## Data notes

- Encoded **ISO-8859-1**, which decodes without error even when wrong (it just produces
  mojibake), so the build asserts that accented names survive the round trip.
- `Organization Structure (EN)` is the chain of command, colon-delimited with LDAP noise
  (`Canada (O=GC,C=CA):Statistics Canada (OU=statcan,…)`) that gets stripped. It is 63% of the
  file's bytes but only ~20k distinct values.
- Emails are listed for only ~59% of people. 89% of those are exactly `firstname.lastname@domain`,
  so they're stored as a domain id and reconstructed in the browser.
- Departments enter their own names, so many teams and titles are stored SHOUTING or in
  lowercase. They're re-cased for display only; anything already mixed case is left alone.

## Known gaps

- **Search is substring, not stemmed**: "data science" does not match the "Data Scientist" title,
  because "scientist" doesn't contain "science". Typing `data scien` finds both.
- Some `(EN)` fields contain both languages crammed together ("Policy Analyst Analyste des
  Politques") — that's the source data.
- "Show all" on a pinned team is stubbed; it lists the first 8 people plus a sub-teams toggle.

## Licence

Contains information licensed under the
[Open Government Licence – Canada](https://open.canada.ca/en/open-government-licence-canada).
See [GEDS](https://geds-sage.gc.ca/en/GEDS?pgid=002) for authoritative, current information.

This page bundles names, work emails, and phone numbers for thousands of public servants. That is
public data, but a single downloadable file is a different exposure profile than GEDS's own
paginated search — worth a thought before sharing it widely.

