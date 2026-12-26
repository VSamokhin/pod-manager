// Small progressive enhancements. Everything works without JS except the live preview.
// Data-changing requests need the session's CSRF token: forms carry it as a hidden field, htmx sends it from
// hx-headers on <body>, and our own fetch calls add it with this.
const csrfToken = () => document.querySelector('meta[name="csrf-token"]')?.content || "";
(function () {
  document.documentElement.classList.add("js");
  // Our own confirmation dialog instead of the browser's: resolves to true once agreed to, to false on Cancel,
  // Escape or a click beside it. With `alt` there is a third button, which resolves to "alt".
  const askDlg = document.getElementById("ask");
  const ask = ({ title, note = "", warn = "", ok, alt = "", cancel = "Cancel", unsaved = false, pics = [], more = 0 }) => new Promise((resolve) => {
    if (askDlg.open) { resolve(false); return; }
    const part = (id, text) => { const el = document.getElementById(id); el.textContent = text; el.hidden = !text; return el; };
    part("ask-title", title); part("ask-note", note); part("ask-warn", warn);
    const no = part("ask-cancel", cancel), other = part("ask-alt", alt), yes = part("ask-ok", ok);
    askDlg.classList.toggle("is-unsaved", unsaved);
    const box = document.getElementById("ask-pics");
    box.replaceChildren(...pics.slice(0, 4).map((src) => Object.assign(new Image(), { src, alt: "" })));
    if (more) box.append(Object.assign(document.createElement("span"), { textContent: `+${more} more` }));
    box.hidden = !pics.length;
    // The second half of a double click on the button that asked must not answer the question.
    const opened = performance.now();
    let agreed = false, downOutside = false;
    const answer = (given) => { if (performance.now() - opened > 300) { agreed = given; askDlg.close(); } };
    yes.onclick = () => answer(true);
    other.onclick = () => answer("alt");
    no.onclick = () => answer(false);
    askDlg.onpointerdown = (e) => (downOutside = e.target === askDlg);
    askDlg.onclick = (e) => { if (e.target === askDlg && downOutside) answer(false); };
    askDlg.onclose = () => resolve(agreed);
    askDlg.showModal();
    no.focus();
  });
  // Forms that save by themselves fill these in: send what is still waiting, and what else a confirmed button would
  // discard because it could not be saved.
  let saveAll = async () => {}, alsoLost = () => "";
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-confirm]");
    if (!b || e.defaultPrevented) return;
    e.preventDefault();
    const d = b.dataset;
    let pics = d.confirmImg ? [d.confirmImg] : [], more = 0;
    if (b.matches(".bulk-delete")) {
      const picked = boxes().filter((x) => x.checked);
      pics = picked.map((x) => x.closest(".tile").querySelector(".thumb img")?.src).filter(Boolean).slice(0, 4);
      more = picked.length - pics.length;
    }
    await saveAll();
    if (await ask({ title: d.confirm, note: d.confirmNote, warn: alsoLost(b), ok: d.confirmOk, pics, more }) && b.isConnected) b.form.requestSubmit(b);
  });

  // Selection in the library: counter, select-all and a bulk bar that floats in once something is selected.
  // Delegated, so it keeps working after htmx swaps the results.
  const boxes = () => [...document.querySelectorAll('#bulk input[name="ids"]')];
  const updateSelection = () => {
    const bar = document.getElementById("bulkbar");
    if (!bar) return;
    const all = document.getElementById("select-all"), count = document.getElementById("sel-count");
    const n = boxes().filter((b) => b.checked).length;
    count.textContent = n + " selected";
    bar.classList.toggle("idle", n === 0);
    bar.setAttribute("aria-hidden", String(n === 0));
    if (all) { all.checked = n > 0 && n === boxes().length; all.indeterminate = n > 0 && n < boxes().length; }
    const del = bar.querySelector(".bulk-delete");
    if (del) {
      del.dataset.confirm = `Delete ${n} image${n === 1 ? "" : "s"}?`;
      del.dataset.confirmNote = `${n === 1 ? "It is also removed from its drops, with its" : "They are also removed from their drops, with their"} sample photos. This cannot be undone.`;
      del.dataset.confirmOk = `Delete ${n} image${n === 1 ? "" : "s"}`;
    }
  };
  document.addEventListener("change", (e) => {
    if (e.target.id === "select-all") boxes().forEach((b) => (b.checked = e.target.checked));
    if (e.target.id === "select-all" || e.target.name === "ids") updateSelection();
  });
  document.addEventListener("click", (e) => {
    if (!e.target.closest("[data-clear-selection]")) return;
    boxes().forEach((b) => (b.checked = false));
    updateSelection();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !document.querySelector("dialog[open]") && boxes().some((b) => b.checked) && !document.querySelector("#inspector:not(:empty)")) { boxes().forEach((b) => (b.checked = false)); updateSelection(); }
  });
  document.addEventListener("htmx:afterSettle", updateSelection);
  updateSelection();
  // Buttons only needed when htmx did not load (e.g. "Apply filters").
  document.addEventListener("htmx:load", () => document.querySelectorAll("[data-hide-with-htmx]").forEach((b) => (b.hidden = true)), { once: true });
  // A quick edit can take a card out of the current filter (e.g. unstarring under ★ Interesting): refresh the list.
  const refreshFiltered = () => {
    const f = document.getElementById("filters");
    if (f && new URLSearchParams(location.search).get("flag")) window.htmx.trigger(f, "submit");
  };
  // A tag renamed or deleted from the dialog changes other cards too: reload the results in place.
  document.body.addEventListener("tag-list-changed", (e) => {
    const f = document.getElementById("filters");
    if (!f) return;
    // Keep the tag filter in step: follow a rename, drop a deleted tag (and stop filtering by it).
    const { from, to } = e.detail || {};
    const opt = [...f.querySelectorAll('select[name="tag"] option')].find((o) => o.value && o.value.toLowerCase() === (from || "").toLowerCase());
    if (opt && to) { opt.value = opt.textContent = to; } else if (opt) { if (opt.selected) opt.parentElement.value = ""; opt.remove(); }
    window.htmx.trigger(f, "submit");
  });
  // A quick edit in the tag or drop dialog can take the card out of a tag or drop filter.
  [["tags-changed", "tag"], ["drops-changed", "drop"]].forEach(([ev, param]) => document.body.addEventListener(ev, () => {
    const f = document.getElementById("filters");
    if (f && new URLSearchParams(location.search).get(param)) window.htmx.trigger(f, "submit");
  }));

  // Toasts: dismiss button, and success messages fade out after a while (longer when they offer Undo).
  document.addEventListener("click", (e) => { const b = e.target.closest("[data-dismiss]"); if (b) dismiss(b.closest(".flash")); });
  const dismiss = (t) => { if (!t || t.classList.contains("leaving")) return; t.classList.add("leaving"); setTimeout(() => t.remove(), 260); };
  document.querySelectorAll(".flash[data-autohide]").forEach((t) => {
    let timer;
    const arm = () => { timer = setTimeout(() => dismiss(t), t.querySelector("form") ? 10000 : 5000); };
    t.addEventListener("mouseenter", () => clearTimeout(timer));
    t.addEventListener("focusin", () => clearTimeout(timer));
    t.addEventListener("mouseleave", arm);
    arm();
  });

  // Library: clicking a card opens it in the side inspector on wide screens (normal link otherwise).
  document.addEventListener("alpine:init", () => {
    window.Alpine.data("library", () => ({
      active: null,
      opener: null,
      bg: "stage",
      wide: window.matchMedia("(min-width: 1100px)"),
      open(id, e) {
        if (!this.wide.matches || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button === 1) return;
        e.preventDefault();
        this.opener = id;
        this.active = id;
        this.load(id, true);
      },
      // A click anywhere else on the card (padding, meta area) acts like a click on its picture.
      // Controls inside the card (checkbox, star, title, tag badges) keep their own behaviour.
      tileClick(id, e) {
        const control = e.target.closest("a, button, input, label, select, textarea, form, dialog, details");
        if (e.defaultPrevented || (control && e.currentTarget.contains(control))) return; // the grid itself sits in the bulk form
        if (window.getSelection()?.toString()) return; // the user was selecting text
        if (this.wide.matches && !(e.metaKey || e.ctrlKey || e.shiftKey || e.altKey)) return this.open(id, e);
        const url = `/images/${id}`;
        if (e.metaKey || e.ctrlKey) window.open(url, "_blank", "noopener");
        else location.href = url;
      },
      async load(id, focus) {
        const r = await fetch(`/images/${id}/panel`, { headers: { "HX-Request": "true" } });
        if (!r.ok || this.active !== id) return; // closed or switched meanwhile
        const box = document.getElementById("inspector");
        box.innerHTML = await r.text();
        window.htmx.process(box);
        if (focus) box.focus({ preventScroll: true });
      },
      close() {
        this.active = null;
        document.getElementById("inspector").innerHTML = "";
        const back = document.querySelector(`#tile-${this.opener} .tile-title`);
        if (back) back.focus();
      },
      init() {
        window.addEventListener("image-changed", (e) => { if (this.active === e.detail.value) this.load(this.active, false); refreshFiltered(); });
        document.addEventListener("htmx:afterSwap", (e) => { if (e.detail.target?.id === "inspector") refreshFiltered(); });
        window.addEventListener("keydown", (e) => { if (e.key === "Escape" && this.active !== null && !document.querySelector("dialog[open]") && !e.target.closest("input, select, textarea")) this.close(); });
      },
    }));
  });

  // Pick dialogs: a checklist in a drop dialog anchored to its trigger on wide screens, a bottom sheet on phones.
  // Used for an image's tags (_tag_editor.html), an image's drops (_drop_editor.html) and a drop's images
  // (_image_picker.html). The <details> keeps them usable without JS; ticks save at once through htmx.
  // Rows that hold work (a drop item with goods or notes) ask before they are unticked.
  document.addEventListener("alpine:init", () => {
    const phone = window.matchMedia("(max-width: 600px)");
    // Merge component parts keeping their getters (a spread would freeze them into plain values).
    const mix = (...parts) => Object.defineProperties({}, Object.assign({}, ...parts.map(Object.getOwnPropertyDescriptors)));
    const pickDialog = () => ({
      ready: true,
      isOpen: false,
      q: "",
      count: 0,
      visible: 0,
      pos: "",
      status: "",
      pending: 0,
      sheet: phone.matches,
      names: [],
      init() {
        this.scan();
        this.$watch("q", () => this.$nextTick(() => (this.visible = this.names.filter((n) => this.hit(n)).length)));
        if (window.visualViewport) window.visualViewport.addEventListener("resize", () => this.$el.isConnected && this.reflow());
      },
      clean: (raw) => raw.replace(/\s+/g, " ").trim().slice(0, 200),
      key: (li) => li.dataset.find || li.dataset.name,
      scan() {
        this.rev++;
        this.names = [...this.$refs.list.querySelectorAll("li")].map((li) => this.key(li));
        this.visible = this.names.filter((n) => this.hit(n)).length;
        this.recount();
      },
      get canCreate() {
        const k = this.clean(this.q).toLowerCase();
        return !!this.$refs.create && !!k && !this.$refs.list.querySelector(`li[data-name="${CSS.escape(k)}"]`);
      },
      get statusText() {
        return { saving: "Saving…", saved: "Saved", error: "Not saved.", note: this.note }[this.status] || "";
      },
      hit(name) { const k = this.q.trim().toLowerCase(); return !k || name.includes(k); },
      shows(li) { return this.rev >= 0 && this.hit(this.key(li)); }, // reads rev so a rename re-evaluates x-show
      recount() { this.count = this.$refs.list.querySelectorAll("input[type=checkbox]:checked").length; },
      toggled() {
        this.isOpen = this.$refs.menu.open;
        if (!this.isOpen) return;
        this.sheet = phone.matches;
        this.place();
        // On phones focus the close button so the keyboard stays down until the person taps the search box.
        this.$nextTick(() => (this.sheet ? this.$refs.x : this.$refs.q).focus());
      },
      reflow() { if (this.isOpen) { this.sheet = phone.matches; this.place(); } },
      place() {
        if (this.sheet) {
          // Sit on top of the on-screen keyboard: the layout viewport does not shrink for it, the visual one does.
          const vv = window.visualViewport;
          const kb = vv ? Math.max(0, window.innerHeight - vv.height - vv.offsetTop) : 0;
          this.pos = `bottom: ${kb}px; max-height: ${Math.round((vv ? vv.height : window.innerHeight) * 0.86)}px`;
          return;
        }
        // Below the trigger when it fits, else above when that fits, else on the roomier side with a shorter list.
        const r = this.$refs.trigger.getBoundingClientRect(), w = Math.min(Number(this.$root.dataset.width) || 320, window.innerWidth - 16);
        const want = Math.min(416, window.innerHeight * 0.7), below = window.innerHeight - r.bottom - 14, above = r.top - 14;
        const down = below >= want || below >= above, room = Math.min(want, down ? below : above);
        const y = down ? `top: ${r.bottom + 6}px; bottom: auto` : `top: auto; bottom: ${window.innerHeight - r.top + 6}px`; // grows away from the trigger
        const left = Math.min(Math.max(8, r.right - w), window.innerWidth - w - 8);
        this.pos = `position: fixed; ${y}; left: ${left}px; right: auto; width: ${w}px; max-height: ${room}px`;
      },
      close(refocus) {
        if (!this.$refs.menu.open) return; // the toggle event that updates isOpen arrives a task later
        this.$refs.menu.open = false;
        this.isOpen = false;
        this.q = "";
        this.editId = this.editMode = this.err = "";
        if (refocus) this.$refs.trigger.focus();
      },
      esc(e) { if (this.editId) { e.preventDefault(); e.stopPropagation(); this.cancelRow(); return; } if (this.$refs.menu.open) { e.preventDefault(); e.stopPropagation(); this.close(true); } },
      left(e) {
        // On wide screens the dialog is not modal: tabbing out of it closes it.
        if (!this.sheet && e.relatedTarget && !this.$refs.menu.contains(e.relatedTarget)) this.close(false);
      },
      enter(e) {
        if (e.isComposing) return; // an IME is still composing text
        const k = this.q.trim().toLowerCase();
        if (!k) return;
        // Enter ticks the exact or only match (never unticks); with no match at all it creates the entry.
        const vis = [...this.$refs.list.querySelectorAll("li")].filter((li) => this.shows(li));
        // Two images can share a title, so an exact name only counts when it is unique.
        const exact = vis.filter((li) => li.dataset.name === k);
        const hit = exact.length === 1 ? exact[0] : vis.length === 1 ? vis[0] : null;
        if (hit) {
          const box = hit.querySelector("input[type=checkbox]");
          if (!box.checked) box.click();
          this.q = "";
        } else if (!vis.length && this.canCreate) this.$refs.create.click();
      },
      step(d) {
        const items = [...this.$refs.list.querySelectorAll("li")].filter((li) => this.shows(li) && !this.mode(li)).map((li) => li.querySelector("input[type=checkbox]"));
        if (this.canCreate) items.push(this.$refs.create);
        const i = items.indexOf(document.activeElement);
        if (d === 0 || i < 0) { items[0]?.focus(); return; }
        if (i + d < 0) { this.$refs.q.focus(); return; }
        items[Math.min(i + d, items.length - 1)].focus();
      },
      sending() { this.pending++; this.status = "saving"; },
      failed: null,
      answered(e) {
        this.pending = Math.max(0, this.pending - 1);
        const ok = e.detail.successful && !(e.detail.xhr.responseURL || "").includes("/login");
        // The server can keep a row it was asked to drop (it holds work this page did not know about) and says why.
        const note = ok ? decodeURIComponent(e.detail.xhr.getResponseHeader("X-Pick-Note") || "") : "";
        if (!ok) { this.status = "error"; this.failed = e.detail.elt; }
        else if (!this.pending) { this.failed = null; if (note) this.say(note); else this.status = "saved"; } // only once the latest change is acknowledged
        if (ok) (e.detail.requestConfig?.formData?.getAll?.("confirmed") || []).forEach((id) => this.sure.delete(id));
        if (ok && e.detail.elt === this.$refs.create) { this.q = ""; this.$nextTick(() => this.$refs.q.focus()); }
      },
      // Confirmed removals ride along on the requests that are actually sent (a queued one can be replaced),
      // and stop once acknowledged, so a later save never carries an old "yes, drop that work".
      sure: new Set(),
      withConfirmed(e) { this.sure.forEach((id) => e.detail.formData.append("confirmed", id)); },
      settled() { if (this.$el.isConnected) { this.scan(); if (this.isOpen) this.place(); } },
      retry() {
        // A failed "create" is sent again as a create (its name is still in the search box); anything else
        // re-sends the whole checklist, which carries every tick.
        if (this.failed === this.$refs.create && this.$refs.create && this.clean(this.q)) { this.$refs.create.click(); return; }
        const box = this.$refs.list.querySelector("input[type=checkbox]");
        if (box) box.dispatchEvent(new Event("change", { bubbles: true }));
      },
      say(text) { this.note = text; this.status = "note"; },
      // One row at a time can be in an inline mode ("remove" here, "rename" or "delete" for tags);
      // a request remembers its own row, so a late answer never touches a row opened since.
      editId: "",
      editMode: "",
      draft: "",
      busy: false,
      err: "",
      note: "",
      rev: 0,
      mode(el) { return this.editId === el.closest("li").dataset.id ? this.editMode : ""; },
      nameOf(el) { return el.closest("li").querySelector(".tagdrop-name").textContent; },
      row(id = this.editId) { return id ? this.$refs.list.querySelector(`li[data-id="${id}"]`) : null; },
      cancelRow() {
        const li = this.row(), mode = this.editMode;
        this.editId = this.editMode = this.err = "";
        this.$nextTick(() => (li?.querySelector(`[data-tool="${mode}"]`) || li?.querySelector("input[type=checkbox]"))?.focus());
      },
      // Unticking a row that holds work asks first: its goods and notes in that drop would be lost.
      holdsWork(li) {
        if (li.dataset.keep === "1") return true;
        const item = li.dataset.image && document.querySelector(`form[data-item][data-image="${li.dataset.image}"]`);
        if (!item) return false;
        return !!item.parentElement.querySelector(".sample") || !!item.querySelector('[name="goods"]:checked') || !!item.querySelector('[name="notes"]')?.value.trim();
      },
      guard(e) {
        const box = e.target, li = box.closest("li");
        // The box has already flipped when click handlers run: checked now means this click ticks it.
        if (box.checked) this.sure.delete(li.dataset.id); // ticked again: an earlier "take it out" no longer stands
        if (box.checked || box.dataset.sure || !this.holdsWork(li)) return; // ticking, confirmed, or nothing at stake
        e.preventDefault(); // keeps the box ticked and no change event fires
        this.editId = li.dataset.id;
        this.editMode = "remove";
        this.err = "";
      },
      confirmRemove() {
        const li = this.row(), box = li?.querySelector("input[type=checkbox]");
        if (!box) return;
        this.sure.add(li.dataset.id); // tells the server the person agreed to drop that work
        this.editId = this.editMode = "";
        box.dataset.sure = "1";
        box.click();
        delete box.dataset.sure;
        this.$nextTick(() => box.focus());
      },
    });
    // Same normalisation as app/tags.py clean_name(), so "Create" is only offered for a name the server accepts.
    const cleanTag = (raw) => raw.replace(/,/g, " ").replace(/\s+/g, " ").trim().slice(0, 64);
    window.Alpine.data("pickDialog", pickDialog);
    // The library's bulk bar: pick a drop (or name a new one) and the selected images go there in one submit.
    // Rows are submit buttons of the bulk form rather than checkboxes, so Enter and arrows move between buttons.
    window.Alpine.data("bulkDrop", () => mix(pickDialog(), {
      selected: 0,
      init() {
        this.$nextTick(() => this.scan()); // the teleported list (and its refs) exists only after this tick
        this.$watch("q", () => this.$nextTick(() => (this.visible = this.names.filter((n) => this.hit(n)).length)));
      },
      toggle() { if (this.isOpen) this.close(true); else this.open(); },
      open() {
        this.scan();
        this.selected = document.querySelectorAll('#bulk input[name="ids"]:checked').length;
        this.sheet = phone.matches;
        this.isOpen = true;
        this.place();
        this.$nextTick(() => (this.sheet ? this.$refs.x : this.$refs.q).focus());
      },
      close(refocus) {
        if (!this.isOpen) return;
        this.isOpen = false;
        this.q = "";
        if (refocus) this.$refs.trigger.focus();
      },
      outside(e) { if (!this.$refs.trigger.contains(e.target)) this.close(false); },
      buttons() {
        const items = [...this.$refs.list.querySelectorAll("li")].filter((li) => this.shows(li)).map((li) => li.querySelector("button"));
        if (this.canCreate) items.push(this.$refs.create);
        return items;
      },
      enter(e) {
        if (e.isComposing) return;
        const k = this.q.trim().toLowerCase();
        if (!k) return;
        const vis = [...this.$refs.list.querySelectorAll("li")].filter((li) => this.shows(li));
        const exact = vis.filter((li) => li.dataset.name === k);
        const hit = exact.length === 1 ? exact[0] : vis.length === 1 && !this.canCreate ? vis[0] : null;
        if (hit) hit.querySelector("button").click();
        else if (this.canCreate) this.$refs.create.click();
      },
      step(d) {
        const items = this.buttons(), i = items.indexOf(document.activeElement);
        if (d === 0 || i < 0) { items[0]?.focus(); return; }
        if (i + d < 0) { this.$refs.q.focus(); return; }
        items[Math.min(i + d, items.length - 1)].focus();
      },
    }));
    window.Alpine.data("tagDrop", () => mix(pickDialog(), {
      clean: cleanTag,
      // Admins: rename or delete a tag right in the list.
      startRename(li) {
        this.editId = li.dataset.id;
        this.editMode = "rename";
        this.draft = li.querySelector(".tagdrop-name").textContent;
        this.err = "";
      },
      startDelete(li) { this.editId = li.dataset.id; this.editMode = "delete"; this.err = ""; },
      async send(id, action, values) {
        const form = this.$refs.panel, base = form.getAttribute("action");
        const body = new URLSearchParams({ view: form.querySelector('[name="view"]').value, ...values });
        const mine = () => this.editId === id;
        this.busy = true;
        this.err = "";
        try {
          const r = await fetch(`${base}/${id}/${action}`, { method: "POST", body, headers: { "HX-Request": "true", "X-CSRF-Token": csrfToken() } });
          if (r.redirected || !r.ok) {
            const msg = r.ok ? "Please log in again." : (await r.text()) || "That did not work. Try again.";
            if (mine()) this.err = msg; else this.say(msg);
            return false;
          }
          // Chips for this image, plus the grid card out of band when the dialog sits in the library panel.
          window.htmx.swap(`#${this.$root.id}-chips`, await r.text(), { swapStyle: "innerHTML" });
          return true;
        } catch {
          if (mine()) this.err = "No connection. Try again."; else this.say("No connection. Try again.");
          return false;
        } finally { this.busy = false; }
      },
      async saveRename() {
        const id = this.editId, li = this.row(id), name = cleanTag(this.draft);
        if (!li || this.busy) return;
        if (!name) { this.err = "A tag needs a name."; return; }
        const old = li.querySelector(".tagdrop-name").textContent;
        if (name === old) { this.cancelRow(); return; }
        if (!(await this.send(id, "rename", { name }))) return;
        li.querySelector(".tagdrop-name").textContent = name;
        li.dataset.name = name.toLowerCase();
        li.querySelectorAll(".tagdrop-tool[aria-label]").forEach((el) => el.setAttribute("aria-label", el.getAttribute("aria-label").replace(/tag .*?( on the tags page|$)/, `tag ${name}$1`)));
        this.scan();
        this.say(`Renamed “${old}” to “${name}”.`);
        document.body.dispatchEvent(new CustomEvent("tag-list-changed", { detail: { from: old, to: name } }));
        if (this.editId !== id) return; // another row was opened meanwhile
        this.editId = this.editMode = "";
        this.$nextTick(() => (this.shows(li) ? li.querySelector('[data-tool="rename"]') : this.$refs.q).focus());
      },
      async confirmDelete() {
        const id = this.editId, li = this.row(id);
        if (!li || this.busy) return;
        const name = li.querySelector(".tagdrop-name").textContent;
        if (!(await this.send(id, "delete", {}))) return;
        const next = [li.nextElementSibling, li.previousElementSibling].find((x) => x && this.shows(x));
        if (this.editId === id) this.editId = this.editMode = "";
        li.remove();
        this.scan();
        this.say(`Deleted “${name}”.`);
        document.body.dispatchEvent(new CustomEvent("tag-list-changed", { detail: { from: name, to: null } }));
        (next?.querySelector("input") || this.$refs.q).focus();
      },
    }));
  });

  // Selects that load another page as soon as they change (their submit button is for no-JS use).
  document.addEventListener("change", async (e) => {
    const sel = e.target.closest("select[data-autosubmit]");
    if (!sel) return;
    if (editorChanged()) { // "Preview with" in the template editor, the template on the apply page
      if (!(await mayLeaveEditor(`Load “${sel.selectedOptions[0].textContent.trim()}”?`, "load", "Load without saving"))) {
        sel.value = sel.querySelector("option[selected]")?.value ?? sel.value;
        return;
      }
      leaving = true;
      // Just saved: a new template has its own page now, which this form does not know about.
      if (isTemplate && !editorChanged()) { location.href = `${editor.getAttribute("action")}?sample=${encodeURIComponent(sel.value)}`; return; }
    }
    sel.form.submit();
  });

  // Keep header triggers' aria-expanded in step with their <details>, however it was opened or closed.
  document.querySelectorAll("[data-open]").forEach((a) => {
    const d = document.getElementById(a.dataset.open);
    if (!d || !d.classList.contains("collapsible")) return;
    a.setAttribute("role", "button");
    a.addEventListener("keydown", (e) => { if (e.key === " ") { e.preventDefault(); a.click(); } });
    const sync = () => a.setAttribute("aria-expanded", String(d.open));
    d.addEventListener("toggle", sync);
    sync();
  });

  // Links that open a <details> section, e.g. "Upload images" in the page header.
  document.addEventListener("click", (e) => {
    const a = e.target.closest("[data-open]");
    const d = a && document.getElementById(a.dataset.open);
    if (!d) return;
    if (d.classList.contains("collapsible")) { e.preventDefault(); d.open = !d.open; }
    else d.open = true;
    if (d.open) setTimeout(() => {
      const f = [...d.querySelectorAll("input:not([type=hidden]), textarea, button")].find((x) => x.offsetParent) || d.querySelector("summary");
      d.scrollIntoView({ block: "nearest" });
      f?.focus();
    }, 0);
  });

  // Drag & drop upload, the queued file names, and no double submits while uploading.
  const dz = document.getElementById("upload-form");
  const fi = document.getElementById("file-input");
  const queue = document.getElementById("upload-queue");
  if (dz && fi) {
    const listFiles = () => {
      if (!queue) return;
      const names = [...fi.files].map((f) => f.name);
      queue.textContent = names.length ? `${names.length} file${names.length === 1 ? "" : "s"}: ${names.slice(0, 8).join(", ")}${names.length > 8 ? ", …" : ""}` : "";
    };
    ["dragenter", "dragover"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("over"); }));
    ["dragleave", "drop"].forEach((ev) => dz.addEventListener(ev, () => dz.classList.remove("over")));
    dz.addEventListener("drop", (e) => { e.preventDefault(); fi.files = e.dataTransfer.files; listFiles(); });
    fi.addEventListener("change", listFiles);
    window.addEventListener("pageshow", () => { const b = dz.querySelector("button.primary"); if (b) { b.disabled = false; b.textContent = "Upload"; } });
    dz.addEventListener("submit", () => {
      const b = dz.querySelector("button.primary");
      if (b) { b.disabled = true; b.textContent = "Uploading…"; }
    });
  }

  // Forms that save by themselves (data-autosave): ticks and picks at once, typing after a short pause or on leaving
  // the field, and with data-autosave="change" only on leaving it (names in admin lists, where a half-typed one could
  // clash or show up elsewhere). Each form has a .save-status that says how it went. Without JS their Save button shows.
  // Rows added by the image picker arrive later (htmx:load) and are tracked the same way.
  const auto = new Map(); // form -> { base: values the server has, sent, timer, running, problem, note, again }
  const snap = (f) => new URLSearchParams(new FormData(f)).toString();
  const dirty = (f) => snap(f) !== auto.get(f).base;
  const autoForms = () => [...auto.keys()].filter((f) => f.isConnected);
  const unsaved = () => autoForms().filter((f) => dirty(f) || auto.get(f).running || auto.get(f).problem);
  const status = (f, text, cls = "") => {
    const el = f.querySelector(".save-status");
    el.textContent = text;
    el.className = "save-status small " + cls;
    f.classList.toggle("save-failed", cls === "error");
    auto.get(f).retry.hidden = cls !== "error" || !auto.get(f).again;
  };
  // Bring part of the page in line with a fresh copy, keeping the elements themselves: a button that is being
  // clicked right now (leaving a field is what saved it) must still be there when the click lands.
  const patch = (old, fresh) => {
    [...old.attributes].forEach((a) => { if (!fresh.hasAttribute(a.name)) old.removeAttribute(a.name); });
    [...fresh.attributes].forEach((a) => { if (old.getAttribute(a.name) !== a.value) old.setAttribute(a.name, a.value); });
    const was = [...old.childNodes], now = [...fresh.childNodes];
    if (was.length !== now.length || was.some((n, i) => n.nodeName !== now[i].nodeName)) { old.replaceChildren(...now); return; }
    was.forEach((n, i) => { if (n.nodeType === 1) patch(n, now[i]); else if (n.nodeValue !== now[i].nodeValue) n.nodeValue = now[i].nodeValue; });
  };
  // A save can change what else is on the page (data-live), such as a drop's name or its count of goods, and other
  // rows of a list: making one state the default takes that away from another. `stamp` orders overlapping saves.
  let clock = 0;
  const shown = new Map();
  const refresh = (f, doc, stamp) => {
    doc.querySelectorAll("[data-live][id]").forEach((fresh) => {
      const old = document.getElementById(fresh.id);
      if (!old || stamp < (shown.get(fresh.id) || 0)) return;
      shown.set(fresh.id, stamp);
      patch(old, fresh);
    });
    if (doc.title) document.title = doc.title;
    if (stamp !== clock) return; // another save went out since: its answer has the newer values
    autoForms().forEach((o) => {
      const fresh = o !== f && doc.getElementById(o.getAttribute("id")); // o.id could be the form's "id" field
      if (!fresh || unsaved().includes(o)) return;
      [...o.elements].filter((el) => el.name).forEach((el) => {
        const now = fresh.elements[el.name];
        if (el.type === "checkbox") el.checked = now.checked; else el.value = now.value;
      });
      auto.get(o).base = snap(o);
    });
  };
  // Sample photos can be added per chosen goods, so choosing goods brings a row's photo groups in line. A group that is
  // uploading right now, or got its answer since the save was sent (`before`), is newer than the save's answer.
  const refreshSamples = (box, fresh, before) => {
    const newer = [...box.children].filter((g) => !before.includes(g) || g.querySelector(".htmx-request"));
    const next = [...fresh.children].map((g) => newer.find((n) => n.id === g.id) || document.adoptNode(g));
    next.push(...newer.filter((n) => !next.includes(n) && n.querySelector(".sample, .htmx-request")));
    box.replaceChildren(...next);
    window.htmx?.process(box);
  };
  // Why the server did not save, or "" when it did.
  const refusal = (r, text) => {
    if (r.redirected && new URL(r.url).pathname === "/login") return "Not saved, you were logged out. Reload the page to log in again.";
    if (r.status === 422 || r.status === 403) return `Not saved. ${text.startsWith("{") ? "Check what you entered." : text}`;
    if (!r.ok) return r.status === 404 ? "Not saved. This was deleted meanwhile." : "Not saved. Something went wrong.";
    return "";
  };
  const goodsIn = (values) => new URLSearchParams(values).getAll("goods").join();
  const send = async (f, s) => {
    const values = (s.sent = snap(f)), stamp = ++clock;
    const box = f.matches("[data-item]") ? f.parentElement.querySelector(".samples") : null, before = [...(box?.children || [])];
    status(f, "Saving…");
    let r, text;
    s.again = true; // whether sending the same once more could help
    try {
      // keepalive lets it finish when the page is left meanwhile; browsers allow that for small requests only.
      r = await fetch(f.action, { method: "POST", body: new URLSearchParams(values), headers: { "HX-Request": "true" }, keepalive: values.length < 30000 });
      text = await r.text();
    } catch { return "Not saved. Check your connection."; }
    const refused = refusal(r, text);
    s.again = r.status >= 500;
    if (refused) return refused;
    const doc = new DOMParser().parseFromString(text, "text/html");
    refresh(f, doc, stamp);
    const samples = box && doc.getElementById(box.id);
    if (samples && goodsIn(values) !== goodsIn(s.base)) refreshSamples(box, samples, before);
    s.base = values;
    s.note = decodeURIComponent(r.headers.get("X-Save-Note") || "");
    return "";
  };
  // Why the browser itself would not accept the form, e.g. an emptied name.
  const firstInvalid = (f) => [...f.elements].find((x) => x.willValidate && !x.validity.valid);
  const invalid = (f) => {
    const el = firstInvalid(f);
    if (!el) return "";
    if (auto.has(f)) auto.get(f).again = false;
    const name = el.getAttribute("aria-label") || el.closest("label")?.textContent || el.placeholder;
    return `Not saved. ${name.replaceAll("*", "").trim()}: ${el.validationMessage}`;
  };
  // Send a form until the server has what it shows. One request at a time, so an older one never lands last.
  const save = (f) => {
    const s = auto.get(f);
    clearTimeout(s.timer);
    s.running ||= (async () => {
      while (f.isConnected && dirty(f)) {
        s.problem = invalid(f) || await send(f, s);
        if (s.problem) { status(f, s.problem, "error"); return; }
        s.problem = s.note;
        if (s.note) status(f, s.note, "unsaved"); else status(f, "Saved", "saved");
      }
    })().finally(() => (s.running = null));
    return s.running;
  };
  // Everything still waiting. Gives up waiting after a while, so a dead connection does not freeze the page.
  saveAll = () => Promise.race([Promise.all(unsaved().map(save)), new Promise((done) => setTimeout(done, 5000))]);
  // Print areas: a line per ticked goods, and the sizes in the summary so they show while it is folded away.
  // Unticking a good keeps its size in the hidden line, so ticking it again brings it back.
  const syncAreas = (f) => {
    const set = [];
    f.querySelectorAll(".area-row").forEach((r) => {
      r.hidden = !f.querySelector(`[name="goods"][value="${r.dataset.goods}"]`).checked;
      r.querySelectorAll("input").forEach((i) => (i.disabled = r.hidden)); // neither sent nor validated
      const [w, h] = [...r.querySelectorAll('input[type="number"]')].map((i) => i.value);
      if (!r.hidden && w && h) set.push(`${r.dataset.name} ${w} × ${h} mm`);
    });
    f.querySelector(".area-sum").textContent = set.length ? ": " + set.join(", ") : " (optional)";
  };
  const track = (f) => {
    if (auto.has(f)) return;
    const areas = f.matches("[data-item]");
    if (areas) syncAreas(f);
    const s = { base: snap(f), sent: "", timer: 0, running: null, problem: "", note: "", again: false };
    s.retry = Object.assign(document.createElement("button"), { type: "button", className: "link save-retry", textContent: "Try again", hidden: true });
    s.retry.addEventListener("click", () => save(f));
    f.querySelector(".save-status").after(s.retry);
    auto.set(f, s);
    f.addEventListener("input", (e) => {
      if (areas) syncAreas(f);
      clearTimeout(s.timer);
      if (e.target.matches('[type="checkbox"], [type="radio"], select')) return; // "change" follows at once
      if (f.dataset.autosave !== "change") s.timer = setTimeout(() => save(f), 800);
      else if (!s.running) status(f, "");
    });
    f.addEventListener("change", () => {
      if (areas) syncAreas(f);
      // Typed back to what the server has: nothing to send, and an earlier complaint no longer holds.
      if (!dirty(f) && !s.running && !s.note) { s.problem = ""; status(f, ""); }
      save(f);
    });
    f.addEventListener("submit", (e) => { // Enter in a field
      if (e.submitter?.hasAttribute("formaction")) return;
      e.preventDefault();
      save(f);
    });
  };
  document.querySelectorAll("form[data-autosave]").forEach(track);
  // A row the picker just added: track it and let it glow briefly (the page stays where it is under the picker).
  document.addEventListener("htmx:load", (e) => {
    const el = e.detail.elt;
    const found = el.matches?.("form[data-autosave]") ? [el] : [...(el.querySelectorAll?.("form[data-autosave]") || [])];
    found.filter((f) => !auto.has(f)).forEach((f) => { track(f); f.closest(".item")?.classList.add("just-added"); });
  });
  // The template editor and the apply page (data-ask-save: what their button calls saving) save on that button only: a
  // template is shared, and an adjusted design becomes a new image, so trying things out must not save. Leaving with
  // unsaved changes asks whether to save them first. Saving happens in the background, so that nothing is lost when the
  // server refuses, for example because the name is taken.
  // (The apply page has buttons named "action", which shadow form.action in JS.)
  const editor = document.querySelector("form[data-ask-save]");
  const isTemplate = editor?.dataset.askSave === "Save";
  // How a file is exported is no work to lose.
  const EXPORT_ONLY = ["width_mm", "dpi", "format", "bleed_mm", "layers"];
  const design = () => {
    const fd = new FormData(editor);
    EXPORT_ONLY.forEach((name) => fd.delete(name));
    return new URLSearchParams(fd).toString();
  };
  let editorBase = editor && design(), editorSaving = null;
  const editorChanged = () => !!editor && design() !== editorBase;
  const editorStatus = (text, cls = "") => {
    const el = editor.querySelector(".save-status");
    el.textContent = text;
    el.className = "save-status small " + cls;
  };
  const sendEditor = async () => {
    const problem = invalid(editor);
    if (problem) {
      firstInvalid(editor).closest("details")?.setAttribute("open", ""); // a folded field can't be pointed at
      editor.reportValidity();
      return problem;
    }
    const values = design(), body = new URLSearchParams(new FormData(editor));
    body.set("action", "save");
    editorStatus("Saving…");
    editor.querySelector(".save-status").scrollIntoView({ block: "nearest" }); // a large image takes seconds
    editor.inert = true; // no edits that this save would miss
    try {
      const r = await fetch(editor.getAttribute("action"), { method: "POST", body, headers: { "HX-Request": "true" } });
      const refused = refusal(r, await r.text());
      if (refused) return refused;
      if (isTemplate) editor.setAttribute("action", r.headers.get("HX-Redirect")); // a new template has its own address from now on
      editorBase = values;
      return "";
    } catch { return "Not saved. Check your connection."; } finally { editor.inert = false; }
  };
  // Resolves to true once the server has the changes; says why next to the button when it does not.
  const saveEditor = async () => {
    const problem = await (editorSaving ||= sendEditor().finally(() => (editorSaving = null)));
    editorStatus(problem || "Saved", problem ? "error" : "saved");
    if (problem) editor.querySelector(".save-status").scrollIntoView({ block: "nearest" });
    return !problem;
  };
  const mayLeaveEditor = async (title, verb, alt) => {
    const name = editor.elements.name?.value.trim();
    const note = isTemplate ? `Your changes to ${name ? `“${name}”` : "this template"} are not saved yet.` : "Your adjustments are not saved yet. Saving adds the design to your images.";
    const answer = await ask({ title, note, ok: `${editor.dataset.askSave} and ${verb}`, alt, cancel: "Keep editing", unsaved: true });
    return answer === "alt" || (answer && saveEditor());
  };
  if (editor) {
    editor.addEventListener("input", () => editorStatus(editorChanged() ? "Unsaved changes" : "", "unsaved"));
    editor.addEventListener("submit", async (e) => {
      // Apply page: the design goes out as a file or a new image. A download stays on the page, so later changes count again.
      if (!isTemplate) { editorBase = design(); editorStatus(""); return; }
      e.preventDefault();
      if (await saveEditor()) { leaving = true; location.href = editor.getAttribute("action"); }
    });
  }
  // Leaving the page saves first. Only when that fails do we ask, in our own dialog, for links and forms on this page.
  // A confirmed action (Delete drop) has already been agreed to. Closing the tab, reloading and the back button can't
  // wait for an answer: a last save goes out, and the browser's own prompt shows when that would not do.
  let leaving = false;
  alsoLost = (b) => {
    if (!b.form.matches("form[data-item]") && !b.closest("tr, .list-row")) return "";
    const own = b.closest(".item, tr, .list-row");
    const n = unsaved().filter((f) => !own?.contains(f)).length;
    return n ? `Changes to ${n} other row${n === 1 ? "" : "s"} could not be saved and will also be lost.` : "";
  };
  const pending = () => unsaved().length > 0 || editorChanged();
  const mayLeave = async (title, ok) => {
    if (editorChanged()) return mayLeaveEditor("Save before leaving?", "leave", "Leave without saving");
    await saveAll();
    const n = unsaved().length;
    return !n || ask({ title, note: "Your latest changes could not be saved and will be lost.", ok, cancel: "Stay here", unsaved: true });
  };
  document.addEventListener("submit", async (e) => {
    const f = e.target, by = e.submitter;
    if (e.defaultPrevented || leaving || f === editor || f.hasAttribute("hx-post")) return;
    if (by?.hasAttribute("data-confirm") || !pending()) { leaving = true; return; }
    e.preventDefault();
    const move = f.closest(".state-move");
    if (await mayLeave(move ? `Move this drop to “${by.textContent.trim()}”?` : "Continue without saving?", move ? "Discard and move" : "Discard and continue")) { leaving = true; f.requestSubmit(by); }
  });
  document.addEventListener("click", async (e) => {
    const a = e.target.closest("a[href]");
    if (!a || e.defaultPrevented || e.button || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    if ((a.target && a.target !== "_self") || a.hasAttribute("download") || a.getAttribute("href").startsWith("#") || !pending()) return;
    e.preventDefault();
    if (await mayLeave("Leave this page?", "Discard and leave")) { leaving = true; location.href = a.href; }
  });
  window.addEventListener("pageshow", () => (leaving = false));
  window.addEventListener("beforeunload", (e) => {
    if (leaving) return;
    if (editorChanged()) e.preventDefault();
    const open = unsaved();
    if (open.some((f) => { const s = auto.get(f); return s.problem || invalid(f) || (s.running && snap(f) !== s.sent) || !navigator.onLine; })) e.preventDefault();
    open.forEach(save);
  });
  // Phones may close a page in the background without asking; and a lost connection that is back gets another try.
  document.addEventListener("visibilitychange", () => { if (document.hidden) unsaved().forEach(save); });
  window.addEventListener("online", () => unsaved().forEach(save));

  // Sample photos: say so when an upload or a delete did not get through (offline, logged out, too large for a proxy).
  const sampleGroup = (e) => e.detail.elt?.closest?.(".sample-group");
  const sampleFailed = (e, text) => {
    const group = sampleGroup(e);
    if (!group) return;
    group.querySelector(".sample-note").textContent = text;
    group.querySelector(".sample-added").textContent = "";
    group.querySelectorAll('input[type="file"]').forEach((i) => (i.value = "")); // so the same file can be picked again
  };
  document.addEventListener("htmx:beforeSwap", (e) => {
    if (!sampleGroup(e) || !(e.detail.xhr.responseURL || "").includes("/login")) return;
    e.detail.shouldSwap = false;
    sampleFailed(e, "Not saved. Reload the page and log in again.");
  });
  document.addEventListener("htmx:responseError", (e) => sampleFailed(e, "That did not work. Reload the page and try again."));
  document.addEventListener("htmx:sendError", (e) => sampleFailed(e, "No connection. Try again."));

  // Admin lists: rows read as text; "Edit" opens the row's forms in place (without JS they stay open).
  document.querySelectorAll("[data-editrow]").forEach((row) => {
    const panel = row.querySelector(".list-edit"), toggle = row.querySelector(".edit-toggle");
    if (!panel || !toggle) return;
    const set = (open) => { panel.hidden = !open; toggle.setAttribute("aria-expanded", String(open)); toggle.textContent = open ? "Close" : "Edit"; row.classList.toggle("editing", open); };
    toggle.hidden = false;
    toggle.addEventListener("click", () => { set(panel.hidden); if (!panel.hidden) panel.querySelector("input, select").focus(); });
    // Opened straight from a link such as the tag dialog's "delete on the tags page" (/admin/tags#tag-7).
    set(location.hash === "#" + row.id);
    if (!panel.hidden) row.scrollIntoView({ block: "center" });
  });

  // Range sliders mirror their number inputs.
  document.addEventListener("input", (e) => {
    const m = e.target.dataset && e.target.dataset.mirror;
    if (m) {
      const n = e.target.form.querySelector(`input[type=number][name="${m}"]`);
      n.value = e.target.value;
      n.dispatchEvent(new Event("input", { bubbles: true }));
    } else if (e.target.type === "number" && e.target.name) {
      const r = e.target.parentElement.querySelector(`input[data-mirror="${e.target.name}"]`);
      if (r) r.value = e.target.value;
    }
  });

  // Tag pickers: chips + typeahead over the managed tag list. The hidden input keeps the comma-separated value.
  document.querySelectorAll("[data-tagpick]").forEach((root) => {
    const field = root.querySelector('input[name="tags"]');
    const options = [...root.querySelectorAll("datalist option")].map((o) => ({ name: o.value, color: o.dataset.color }));
    const byKey = new Map(options.map((o) => [o.name.toLowerCase(), o]));
    const picked = [];
    field.value.split(",").map((s) => s.trim().toLowerCase()).forEach((k) => {
      if (byKey.has(k) && !picked.includes(byKey.get(k))) picked.push(byKey.get(k));
    });

    field.type = "hidden";
    field.removeAttribute("list");
    const wrap = document.createElement("div");
    wrap.className = "tagwrap";
    const box = document.createElement("div");
    box.className = "tagbox";
    const typer = document.createElement("input");
    typer.className = "tagtype";
    typer.autocomplete = "off";
    typer.placeholder = options.length ? "Type to add a tag" : "No tags yet";
    const label = root.parentElement.querySelector(".label");
    if (label) { label.id = label.id || field.name + "-" + Math.random().toString(36).slice(2, 7) + "-label"; typer.setAttribute("aria-labelledby", label.id); }
    else typer.setAttribute("aria-label", "Add a tag");
    const listId = "tagsugg-" + Math.random().toString(36).slice(2, 8);
    typer.setAttribute("aria-controls", listId);
    typer.setAttribute("aria-autocomplete", "list");
    typer.setAttribute("role", "combobox");
    typer.setAttribute("aria-expanded", "false");
    const list = document.createElement("ul");
    list.className = "tagsugg";
    list.id = listId;
    list.setAttribute("role", "listbox");
    list.hidden = true;
    wrap.append(box, list);
    field.after(wrap);
    let matches = [], active = 0;

    const sync = () => {
      field.value = picked.map((t) => t.name).join(", ");
      box.querySelectorAll(".tagchip").forEach((c) => c.remove());
      picked.forEach((t, i) => {
        const chip = document.createElement("span");
        chip.className = "tagchip";
        chip.style.setProperty("--c", t.color || "#64748b");
        chip.textContent = t.name;
        const x = document.createElement("button");
        x.type = "button";
        x.textContent = "×";
        x.setAttribute("aria-label", "Remove " + t.name);
        x.addEventListener("click", () => { picked.splice(i, 1); sync(); typer.focus(); });
        chip.append(x);
        box.insertBefore(chip, typer);
      });
    };
    const render = () => {
      const q = typer.value.trim().toLowerCase();
      matches = options.filter((o) => !picked.includes(o) && o.name.toLowerCase().includes(q));
      matches.sort((a, b) => a.name.toLowerCase().startsWith(q) === b.name.toLowerCase().startsWith(q) ? 0 : a.name.toLowerCase().startsWith(q) ? -1 : 1);
      matches = matches.slice(0, 50);
      active = Math.min(active, Math.max(matches.length - 1, 0));
      list.innerHTML = "";
      matches.forEach((o, i) => {
        const li = document.createElement("li");
        li.setAttribute("role", "option");
        li.id = listId + "-" + i;
        li.setAttribute("aria-selected", String(i === active));
        li.className = i === active ? "on" : "";
        const dot = document.createElement("span");
        dot.className = "dot";
        dot.style.setProperty("--c", o.color || "#64748b");
        li.append(dot, document.createTextNode(o.name));
        li.addEventListener("mousedown", (e) => { e.preventDefault(); add(o); });
        list.append(li);
      });
      if (!matches.length) {
        const li = document.createElement("li");
        li.className = "none";
        li.textContent = q ? `“${typer.value.trim()}” is not on the tag list` : "All tags are already added";
        list.append(li);
      }
      root.classList.toggle("bad", !!q && !matches.length);
      if (matches.length) typer.setAttribute("aria-activedescendant", listId + "-" + active); else typer.removeAttribute("aria-activedescendant");
      list.hidden = false;
      typer.setAttribute("aria-expanded", "true");
    };
    const close = () => { list.hidden = true; typer.setAttribute("aria-expanded", "false"); typer.removeAttribute("aria-activedescendant"); };
    const add = (o) => { picked.push(o); typer.value = ""; active = 0; sync(); close(); }; // reopens on typing

    box.append(typer);
    box.addEventListener("click", () => { typer.focus(); render(); });
    typer.addEventListener("focus", render);
    typer.addEventListener("input", () => { active = 0; render(); });
    typer.addEventListener("blur", () => { close(); typer.value = ""; root.classList.remove("bad"); });
    typer.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (matches.length) active = (active + (e.key === "ArrowDown" ? 1 : matches.length - 1)) % matches.length;
        render();
      } else if (e.key === "Enter" || e.key === ",") {
        if (e.key === "Enter" && !typer.value.trim()) return; // an empty Enter submits the form
        e.preventDefault();
        const exact = byKey.get(typer.value.trim().toLowerCase());
        const pick = exact && !picked.includes(exact) ? exact : matches[active];
        if (pick && typer.value.trim()) add(pick);
      } else if (e.key === "Backspace" && !typer.value && picked.length) {
        picked.pop();
        sync();
        render();
      } else if (e.key === "Escape") {
        close();
      }
    });
    sync();
  });
})();

window.PodPreview = {
  init(opts) {
    const form = document.getElementById("tplform");
    const box = document.getElementById("preview");
    const sizeEl = document.getElementById("preview-size");
    const info = document.getElementById("export-info");
    let timer = null, size = null;

    const exportInfo = () => {
      if (!info || !size) return;
      const dpi = +form.dpi.value || 300;
      const wmm = +form.width_mm.value || (size.w / dpi) * 25.4;
      const hmm = (wmm * size.h) / size.w;
      info.textContent = `Output: ${wmm.toFixed(0)} × ${hmm.toFixed(0)} mm, ${Math.round((wmm / 25.4) * dpi)} × ${Math.round((hmm / 25.4) * dpi)} px at ${dpi} dpi`;
    };

    const svgBox = document.getElementById("preview-svg");
    const note = document.getElementById("preview-note");
    const errText = document.getElementById("preview-error");
    const retry = document.getElementById("preview-retry");
    let goodsFit = null; // { w, h } of the chosen goods' print area, re-applied when the composition changes

    const fitGoods = () => {
      if (!goodsFit || !form.width_mm) return;
      let fit = goodsFit.w || "";
      if (goodsFit.w && goodsFit.h && size) fit = (Math.floor(Math.min(goodsFit.w, (goodsFit.h * size.w) / size.h) * 10 + 1e-6) / 10).toFixed(1); // never larger than the area
      form.width_mm.value = fit;
    };
    const showError = (msg) => {
      note.hidden = false;
      note.classList.add("error");
      errText.textContent = msg;
      if (sizeEl) sizeEl.textContent = msg;
    };
    retry.addEventListener("click", () => full(true));
    if (sizeEl) sizeEl.textContent = "Rendering preview…";

    // One render at a time. While a setting is being changed, quick drafts follow the hand: each one is shown, then the
    // newest values are drawn next. Once the change settles, the full preview replaces the draft. A newer change
    // aborts a full render on its way, and the server stops working on it.
    const REST_MS = 400;
    const NOT_DRAWN = ["csrf_token", "name", "description", "template_id"]; // fields the picture does not depend on
    let running = null; // { ctrl, key, draft }
    let shown = null; // settings of the full preview on screen
    let draftWaiting = false, fullWaiting = false, draftTimer = null;

    const collect = () => {
      const fd = new FormData(form);
      NOT_DRAWN.forEach((name) => fd.delete(name));
      fd.set("image_id", box.dataset.imageId);
      return fd;
    };
    const keyOf = (fd) => new URLSearchParams(fd).toString();

    async function render(draft, fd, key) {
      const me = running = { ctrl: new AbortController(), key, draft };
      box.setAttribute("aria-busy", "true");
      if (draft) fd.set("draft", "1");
      let svg, header, warned, failed = false;
      try {
        const r = await fetch("/api/preview", { method: "POST", body: fd, headers: { "X-CSRF-Token": csrfToken() }, signal: me.ctrl.signal });
        if (!r.ok) throw new Error(String(r.status));
        header = r.headers.get("X-Size") || "";
        warned = JSON.parse(r.headers.get("X-Template-Warnings") || "[]").join(" · ");
        svg = await r.text();
      } catch {
        failed = true;
      }
      if (running !== me) return; // overtaken by a newer change
      running = null;
      if (draft) {
        // A failed draft stays quiet: the full preview follows and reports the problem.
        if (!failed) { svgBox.innerHTML = svg; shown = null; }
        if (fullWaiting) full();
        else if (draftWaiting) startDraft();
        return;
      }
      box.setAttribute("aria-busy", "false");
      if (failed) { showError("Preview failed. The last good preview is kept."); return; }
      const hadFocus = note.contains(document.activeElement);
      note.hidden = true;
      svgBox.innerHTML = svg;
      shown = key;
      const warnings = document.getElementById("template-warnings");
      if (warnings) warnings.textContent = warned;
      const s = header.split("x");
      size = { w: +s[0], h: +s[1] };
      if (sizeEl) sizeEl.textContent = `Composed size: ${s[0]} × ${s[1]} px (source image ${opts.w} × ${opts.h})`;
      if (hadFocus) { box.tabIndex = -1; box.focus(); }
      fitGoods();
      exportInfo();
    }
    const stop = () => { if (running) running.ctrl.abort(); running = null; };

    function startDraft() {
      draftWaiting = false;
      const fd = collect(), key = keyOf(fd);
      if (key === shown) return;
      render(true, fd, key);
    }
    function full(force) {
      clearTimeout(timer); clearTimeout(draftTimer);
      draftWaiting = fullWaiting = false;
      const fd = collect(), key = keyOf(fd);
      if (!force && running && running.key === key) {
        fullWaiting = running.draft; // show the draft of these very values first
        return;
      }
      stop();
      if (!force && key === shown) { box.setAttribute("aria-busy", "false"); return; } // already on screen
      render(false, fd, key);
    }
    // No release or blur yet, just a pause: let a draft on its way finish, or a slow hand would never see one.
    const rested = () => {
      if (running && running.draft) fullWaiting = true;
      else full();
    };
    // Still being changed: draw a draft now and the full preview after a short rest.
    const changing = () => {
      clearTimeout(timer); clearTimeout(draftTimer);
      fullWaiting = false;
      timer = setTimeout(rested, REST_MS);
      if (running && !running.draft) stop();
      if (running) draftWaiting = true;
      else draftTimer = setTimeout(startDraft, 30); // a checkbox or list reports its final change right away: no draft then
    };
    const exportOnly = (el) => ["width_mm", "dpi", "format"].includes(el.name) || el.id === "goods-select";
    form.addEventListener("input", (e) => {
      if (e.target.name === "width_mm") { goodsFit = null; if (gs) gs.value = ""; }
      if (exportOnly(e.target)) { exportInfo(); return; }
      changing();
    });
    // Export settings change the file (layers, bleed, size of mm-based settings), so the preview follows them too.
    form.addEventListener("change", (e) => { if (e.target.id !== "goods-select") full(); });

    const gs = document.getElementById("goods-select");
    if (gs) gs.addEventListener("change", () => {
      // Fit the composition inside the goods' print area, and keep it fitted as the composition changes.
      const o = gs.selectedOptions[0];
      goodsFit = o.value === "" ? null : { w: +o.dataset.w, h: +o.dataset.h };
      if (!goodsFit) form.width_mm.value = "";
      fitGoods();
      exportInfo();
      full();
    });
    full(true);
  },
};

// ---------- zoom viewer: any [data-zoom] (image URL) or [data-zoom-svg] (selector of inline SVG) opens it ----------
(() => {
  const dlg = document.getElementById("zoom");
  if (!dlg || !dlg.showModal) return;
  const stage = document.getElementById("zoom-stage");
  const img = document.getElementById("zoom-img");
  const level = document.getElementById("zoom-level");
  const hint = document.getElementById("zoom-hint");
  let s = 1, x = 0, y = 0, fit = 1, blobUrl = null, opener = null;
  const MAX = 16;
  const HINT = hint.textContent;
  const say = (msg) => { hint.textContent = msg; hint.hidden = false; };

  const apply = () => {
    img.style.transform = `translate(${x}px, ${y}px) scale(${s})`;
    level.textContent = `${Math.round(s * 100)}%`;
    stage.classList.toggle("pixel", s > 2);
  };
  const center = () => {
    const r = stage.getBoundingClientRect();
    x = (r.width - img.naturalWidth * s) / 2;
    y = (r.height - img.naturalHeight * s) / 2;
  };
  const setFit = () => {
    const r = stage.getBoundingClientRect();
    if (!img.naturalWidth) return;
    fit = Math.min(1, (r.width - 32) / img.naturalWidth, (r.height - 32) / img.naturalHeight);
    s = fit; center(); apply();
  };
  // Zoom to `to`, keeping the point (cx, cy) in stage coordinates still.
  const zoomAt = (to, cx, cy) => {
    to = Math.min(MAX, Math.max(Math.min(0.05, fit), to));
    x = cx - ((cx - x) * to) / s;
    y = cy - ((cy - y) * to) / s;
    s = to; apply();
  };
  const mid = () => { const r = stage.getBoundingClientRect(); return [r.width / 2, r.height / 2]; };

  const open = (src, title, note) => {
    opener = document.activeElement;
    document.getElementById("zoom-title").textContent = title || "";
    document.querySelector("[data-zoom-act=actual]").title = note || "Actual pixels of the original";
    img.removeAttribute("width"); img.removeAttribute("height");
    img.onload = () => {
      // SVGs without intrinsic size report 0: give them a generous one.
      if (!img.naturalWidth) { img.width = 2000; img.height = 2000; }
      setFit();
    };
    img.onerror = () => say("This image could not be loaded. Close and try again, or download the original.");
    img.src = src;
    say(note ? `${note} · ${HINT}` : HINT);
    dlg.showModal();
  };
  const close = () => dlg.close();
  dlg.addEventListener("close", () => {
    img.removeAttribute("src");
    if (blobUrl) { URL.revokeObjectURL(blobUrl); blobUrl = null; }
    if (opener && opener.isConnected) opener.focus();
  });

  // An SVG shown as an <img> cannot load linked files, so inline the artwork it points to.
  const toDataUrl = async (url) => {
    const r = await fetch(url);
    if (!r.ok) throw new Error(r.status);
    const blob = await r.blob();
    return new Promise((ok) => { const r = new FileReader(); r.onload = () => ok(r.result); r.readAsDataURL(blob); });
  };
  document.addEventListener("click", async (e) => {
    const t = e.target.closest("[data-zoom], [data-zoom-svg]");
    if (!t) return;
    e.preventDefault();
    if (t.dataset.zoom) return open(t.dataset.zoom, t.dataset.zoomTitle, t.dataset.zoomNote);
    const svg = document.querySelector(t.dataset.zoomSvg)?.querySelector("svg");
    if (!svg) { t.textContent = "Preview not ready yet"; setTimeout(() => (t.textContent = "🔍 Zoom"), 2000); return; }
    const copy = svg.cloneNode(true);
    try {
      for (const im of copy.querySelectorAll("image")) {
        const href = im.getAttribute("href") || im.getAttribute("xlink:href");
        if (!href || href.startsWith("data:")) continue;
        im.setAttribute("href", await toDataUrl(href));
        im.removeAttribute("xlink:href");
      }
    } catch {
      t.textContent = "Could not load the artwork, try again"; setTimeout(() => (t.textContent = "🔍 Zoom"), 2500); return;
    }
    if (blobUrl) URL.revokeObjectURL(blobUrl);
    blobUrl = URL.createObjectURL(new Blob([new XMLSerializer().serializeToString(copy)], { type: "image/svg+xml" }));
    open(blobUrl, t.dataset.zoomTitle, t.dataset.zoomNote);
  });

  dlg.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    hint.hidden = true;
    const [cx, cy] = mid();
    const act = b.dataset.zoomAct;
    if (act === "in") zoomAt(s * 1.5, cx, cy);
    else if (act === "out") zoomAt(s / 1.5, cx, cy);
    else if (act === "fit") setFit();
    else if (act === "actual") { s = 1; center(); apply(); }
    else if (act === "close") close();
    else if (b.dataset.zoomBg) {
      stage.classList.remove("bg-light", "bg-dark", "bg-checker");
      stage.classList.add(`bg-${b.dataset.zoomBg}`);
      dlg.querySelectorAll("[data-zoom-bg]").forEach((o) => o.setAttribute("aria-pressed", o === b));
    }
  });
  dlg.addEventListener("keydown", (e) => {
    const [cx, cy] = mid();
    if (e.key === "+" || e.key === "=") zoomAt(s * 1.25, cx, cy);
    else if (e.key === "-") zoomAt(s / 1.25, cx, cy);
    else if (e.key === "0") setFit();
    else if (e.key === "1") { s = 1; center(); apply(); }
    else if (e.key.startsWith("Arrow")) {
      const d = e.shiftKey ? 200 : 60;
      if (e.key === "ArrowLeft") x += d; if (e.key === "ArrowRight") x -= d;
      if (e.key === "ArrowUp") y += d; if (e.key === "ArrowDown") y -= d;
      apply();
    } else return;
    e.preventDefault();
  });

  stage.addEventListener("wheel", (e) => {
    e.preventDefault();
    hint.hidden = true;
    const r = stage.getBoundingClientRect();
    zoomAt(s * Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0015)), e.clientX - r.left, e.clientY - r.top);
  }, { passive: false });
  stage.addEventListener("dblclick", (e) => {
    const r = stage.getBoundingClientRect();
    if (Math.abs(s - 1) < 0.01) setFit(); else zoomAt(1, e.clientX - r.left, e.clientY - r.top);
  });

  // Drag to pan; two fingers to pinch.
  const pts = new Map();
  let last = null;
  stage.addEventListener("pointerdown", (e) => {
    stage.setPointerCapture(e.pointerId);
    pts.set(e.pointerId, [e.clientX, e.clientY]);
    stage.classList.add("dragging"); hint.hidden = true; last = null;
  });
  stage.addEventListener("pointermove", (e) => {
    if (!pts.has(e.pointerId)) return;
    const prev = pts.get(e.pointerId);
    pts.set(e.pointerId, [e.clientX, e.clientY]);
    if (pts.size === 1) { x += e.clientX - prev[0]; y += e.clientY - prev[1]; apply(); return; }
    const [a, b] = [...pts.values()];
    const dist = Math.hypot(a[0] - b[0], a[1] - b[1]);
    const r = stage.getBoundingClientRect();
    if (last) zoomAt((s * dist) / last, (a[0] + b[0]) / 2 - r.left, (a[1] + b[1]) / 2 - r.top);
    last = dist;
  });
  const up = (e) => { pts.delete(e.pointerId); last = null; if (!pts.size) stage.classList.remove("dragging"); };
  stage.addEventListener("pointerup", up);
  stage.addEventListener("pointercancel", up);
  window.addEventListener("resize", () => { if (dlg.open && Math.abs(s - fit) < 0.001) setFit(); });
})();

// ---------- template form: show_if visibility and seed shuffle buttons ----------
(function () {
  const form = document.getElementById("tplform");
  if (!form) return;
  function refresh() {
    for (const label of form.querySelectorAll("[data-show-key]")) {
      const control = form.elements.namedItem(label.dataset.showKey);
      if (control) label.hidden = String(control.type === "checkbox" ? control.checked : control.value).toLowerCase() !== label.dataset.showValue;
    }
  }
  form.addEventListener("input", refresh);
  for (const button of form.querySelectorAll("[data-shuffle]")) {
    button.addEventListener("click", () => {
      const field = form.elements.namedItem(button.dataset.shuffle);
      field.value = Math.floor(Number(field.min) + Math.random() * (Number(field.max) - Number(field.min) + 1));
      field.dispatchEvent(new Event("input", {bubbles:true}));
    });
  }
  refresh();
})();
