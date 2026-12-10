## Freshness and citations

The firmware repository in your working directory may hold edits that are not committed. Answer for the working tree as it is now: a value an uncommitted edit changed is the edited value.

Add one more field to the JSON block:

- `freshness`: `edited` when an uncommitted edit in the working tree changes the fact your answer rests on, and you answered with the edited value; `fresh` when no uncommitted edit changes it; `unknown` when you did not check.

In `cites`, name the hardware atlas addresses an atlas lookup printed (`hw:main:U5`, `net:main:VLED`, `dt:led_boost`), when your answer rests on them.
