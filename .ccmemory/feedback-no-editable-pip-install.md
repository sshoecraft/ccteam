---
name: feedback-no-editable-pip-install
description: Never pip install -e; install packages as a normal (non-editable) install. User rejected editable installs emphatically.
metadata:
  type: feedback
tags: [pip, install, feedback]
---

Never use `pip install -e` / editable installs. Install with `python3 -m pip install --user <path>` (a normal wheel install).

**Why:** the user rejected an offered editable install with "NO EDITABLE INSTALL!!!!". Source trees here live on NFS (`/src`) shared across nodes; an editable install makes the installed command track whatever is in the tree at that moment, from any node.

**How to apply:** when installing a project from source, build and install it normally; reinstall after changes instead of linking to the tree. If an earlier session left an editable install behind (e.g. ccteam on another node), point it out — it needs replacing with a normal install.
