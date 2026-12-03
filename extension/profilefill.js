// Fills the parts of an application that come from the person's Riseply
// "Autofill profile": work history, education, standard answers, optional
// self-identification answers, and their saved answers to common questions.
//
// Rules this file never breaks:
//  - It only writes a value the person chose or wrote themselves.
//  - A blank profile answer means "leave the question alone".
//  - It never overwrites a field that already has a value or a selection.
//  - It never clicks "Add", "Next" or "Submit". For a second job or school
//    the person adds the block themselves and presses Autofill again.
//  - It never guesses between answer choices: no clear match, no fill.
//
// Plain DOM code with no extension APIs, so it can be tested on a normal page.
(function () {
  const RF = {};

  // ---------- reading the page ----------

  function visible(el) {
    return !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  }

  function norm(s) {
    return String(s || "").replace(/\s+/g, " ").trim().toLowerCase();
  }

  function labelText(el) {
    const bits = [];
    if (el.id) {
      const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (l) bits.push(l.textContent);
    }
    const wrap = el.closest("label");
    if (wrap) bits.push(wrap.textContent);
    const by = el.getAttribute("aria-labelledby");
    if (by) by.split(/\s+/).forEach((id) => { const n = document.getElementById(id); if (n) bits.push(n.textContent); });
    bits.push(el.getAttribute("aria-label") || "", el.getAttribute("placeholder") || "");
    if (!bits.join("").trim()) bits.push(el.name || "", el.id || "");
    return norm(bits.join(" ").replace(/\*/g, " "));
  }

  function controls(selector) {
    return Array.from(document.querySelectorAll(selector)).filter(visible);
  }

  const TEXT_INPUTS = 'input:not([type]), input[type="text"], input[type="search"], input[type="number"], textarea';

  function isEmpty(el) {
    return !String(el.value || "").trim();
  }

  // Types a value the way a person would, because many application sites
  // (React, Angular, Vue and custom components) only notice a change that looks
  // like typing: focus, an "insert text" edit, then leaving the field so it is
  // marked as visited and its "required" message clears. Setting .value and
  // firing a bare event only works on the simplest forms.
  function setValue(el, value) {
    value = String(value);
    const text = el.tagName === "INPUT" || el.tagName === "TEXTAREA";
    if (text && value !== "" && !el.readOnly && !el.disabled) {
      try {
        el.focus();
        el.select();
        // execCommand fires the same events as real typing, so framework state updates.
        if (document.execCommand("insertText", false, value) && el.value === value) {
          el.dispatchEvent(new Event("change", { bubbles: true }));
          el.blur();
          return;
        }
      } catch (e) { /* fall through to the direct write below */ }
    }
    const proto = Object.getPrototypeOf(el);
    const desc = Object.getOwnPropertyDescriptor(proto, "value");
    if (desc && desc.set) desc.set.call(el, value); else el.value = value;
    try {
      el.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: value ? "insertText" : "deleteContentBackward", data: value || null }));
    } catch (e) {
      el.dispatchEvent(new Event("input", { bubbles: true }));
    }
    el.dispatchEvent(new Event("change", { bubbles: true }));
    if (text) { try { el.dispatchEvent(new FocusEvent("blur")); el.dispatchEvent(new FocusEvent("focusout", { bubbles: true })); } catch (e) {} }
  }

  // Typeahead boxes (pick-from-a-list widgets) are not plain text.
  const SEARCH_INPUT = 'input[data-automation-id="searchBox"], input[role="combobox"], input[aria-haspopup="listbox"], input[aria-autocomplete="list"]';
  function isSearchInput(el) { return el.matches && el.matches(SEARCH_INPUT); }

  // What this run changed, so the person can see it and undo it. Fields are
  // only ever filled while empty, so undoing is putting the old state back.
  let changes = [];
  function note(kind, el, label, value, undo) {
    if (el && el.type === "password") return;
    changes.push({ kind, el, label: String(label || "").trim().slice(0, 140), value: String(value || "").trim().slice(0, 140), undo });
  }

  function fillText(el, value) {
    if (!value || !isEmpty(el) || el.disabled || el.readOnly || isSearchInput(el)) return false;
    setValue(el, value);
    note("text", el, labelText(el), value, () => setValue(el, ""));
    return true;
  }

  // ---------- choosing among options ----------

  function isPlaceholder(t) {
    return /^(select( one)?|please select|choose( one)?|--+.*--+|)$/i.test((t || "").trim());
  }

  // First option whose text matches one of the patterns, in pattern order.
  function pickByPatterns(texts, patterns) {
    for (const p of patterns) {
      const i = texts.findIndex((t) => p.test(t));
      if (i !== -1) return i;
    }
    return -1;
  }

  function setSelect(sel, value) {
    sel.value = value;
    sel.dispatchEvent(new Event("input", { bubbles: true }));
    sel.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function fillSelect(sel, patterns) {
    if (sel.disabled) return false;
    const cur = sel.selectedOptions[0]?.text || "";
    if (sel.value && !isPlaceholder(cur)) return false; // already answered
    const texts = Array.from(sel.options).map((o) => norm(o.text));
    const i = pickByPatterns(texts, patterns);
    if (i === -1 || isPlaceholder(sel.options[i].text)) return false;
    const before = sel.value;
    setSelect(sel, sel.options[i].value);
    note("choice", sel, labelText(sel), sel.options[i].text, () => setSelect(sel, before));
    return true;
  }

  function precedingHeading(el) {
    const hs = Array.from(document.querySelectorAll('h1, h2, h3, h4, legend, [role="heading"]'))
      .filter((h) => h.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING);
    return hs.length ? hs[hs.length - 1].textContent : "";
  }

  // "Pick one" questions drawn as a few checkboxes (Yes / No / I do not want
  // to answer) behave like radios, so they are grouped the same way.
  function checkboxClusters() {
    const boxes = controls('input[type="checkbox"]');
    const seen = new Set(), out = [];
    boxes.forEach((cb) => {
      if (seen.has(cb)) return;
      let box = cb.parentElement;
      while (box && box !== document.body && boxes.filter((b) => box.contains(b)).length < 2) box = box.parentElement;
      if (!box || box === document.body) return;
      const inside = boxes.filter((b) => box.contains(b));
      if (inside.length > 6) return;
      const texts = inside.map((b) => norm(labelText(b) || b.value));
      if (!texts.every((t) => /^(yes|no|i (do not|don'?t|am|identify|have|prefer|choose)|decline|prefer|not )/.test(t))) return;
      inside.forEach((b) => seen.add(b));
      out.push({ question: norm(precedingHeading(inside[0]) + " " + box.textContent.slice(0, 500)), radios: inside, texts });
    });
    return out;
  }

  // Yes / No drawn as pill buttons (no radio input at all), as on JPMorgan's
  // and many Oracle / custom forms. Grouped like radios: a few yes-or-no style
  // buttons side by side, with the question in the text just above them.
  const CHOICE_TEXT = /^(yes|no|i (do not|don'?t|am|identify|have|prefer|choose)|decline|prefer|not )/;
  function isOn(el) {
    if (el.checked) return true;
    if (el.getAttribute) {
      if (el.getAttribute("aria-pressed") === "true" || el.getAttribute("aria-checked") === "true") return true;
      if (/(^|[\s_-])(selected|active|checked|is-selected|is-active)([\s_-]|$)/i.test(el.getAttribute("class") || "")) return true;
    }
    return false;
  }
  function buttonGroups() {
    const cands = controls('button, [role="radio"], [role="button"]').filter((b) => {
      const t = norm(b.textContent);
      return t.length > 0 && t.length <= 40 && CHOICE_TEXT.test(t);
    });
    const seen = new Set(), out = [];
    cands.forEach((b) => {
      if (seen.has(b)) return;
      let box = b.parentElement;
      while (box && box !== document.body && cands.filter((c) => box.contains(c)).length < 2) box = box.parentElement;
      if (!box || box === document.body) return;
      const inside = cands.filter((c) => box.contains(c));
      if (inside.length > 4) return;
      // Nothing else clickable in the same box, or it is a toolbar, not a question.
      if (controls("button, [role='radio'], [role='button'], a").filter((c) => box.contains(c) && !inside.includes(c)).length) return;
      inside.forEach((c) => seen.add(c));
      let q = "", node = box, hops = 0;
      while (node && hops < 4 && !norm(q)) {
        let prev = node.previousElementSibling;
        while (prev && !norm(prev.textContent)) prev = prev.previousElementSibling;
        if (prev) q = prev.textContent;
        node = node.parentElement; hops++;
      }
      out.push({ question: norm(q.replace(/\*/g, " ")), radios: inside, texts: inside.map((c) => norm(c.textContent)) });
    });
    return out;
  }

  // Radio groups: the question is the fieldset legend or the nearest text
  // above the first radio; the choices are the radios' own labels.
  function radioGroups() {
    const byName = new Map();
    controls('input[type="radio"]').forEach((r) => {
      if (!r.name) return;
      if (!byName.has(r.name)) byName.set(r.name, []);
      byName.get(r.name).push(r);
    });
    const radios = Array.from(byName.values()).map((radios) => {
      const first = radios[0];
      const fs = first.closest("fieldset");
      const legend = fs?.querySelector("legend");
      let q = legend ? legend.textContent : "";
      if (!norm(q)) {
        let node = first.closest("label") || first;
        let hops = 0;
        while (node && hops < 4 && !norm(q)) {
          let prev = node.previousElementSibling;
          while (prev && !norm(prev.textContent)) prev = prev.previousElementSibling;
          if (prev && !prev.querySelector('input[type="radio"]')) q = prev.textContent;
          node = node.parentElement; hops++;
        }
      }
      return { question: norm(q.replace(/\*/g, " ")), radios, texts: radios.map((r) => norm(labelText(r) || r.value)) };
    });
    return radios.concat(checkboxClusters(), buttonGroups());
  }

  function pickRadio(group, i) {
    group.radios[i].click();
    const isInput = group.radios[i].tagName === "INPUT";
    note("choice", group.radios[i], group.question, group.texts[i], !isInput ? null : () => {
      const r = group.radios[i];
      r.checked = false;
      r.dispatchEvent(new Event("input", { bubbles: true }));
      r.dispatchEvent(new Event("change", { bubbles: true }));
    });
  }

  function fillRadio(group, patterns) {
    if (group.radios.some(isOn)) return false;
    const i = pickByPatterns(group.texts, patterns);
    if (i === -1) return false;
    pickRadio(group, i);
    return true;
  }

  // ---------- custom dropdowns (button + pop-up list, typeahead) ----------

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  let pending = [];

  function customQuestion(el) {
    let t = "";
    if (el.id) {
      const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (l) t = l.textContent;
    }
    if (!norm(t)) {
      const by = el.getAttribute("aria-labelledby");
      if (by) by.split(/\s+/).forEach((id) => { const n = document.getElementById(id); if (n) t += " " + n.textContent; });
    }
    if (!norm(t)) t = el.getAttribute("aria-label") || "";
    if (!norm(t)) {
      let node = el, hops = 0;
      while (node && hops < 3 && !norm(t)) {
        let prev = node.previousElementSibling;
        while (prev && !norm(prev.textContent)) prev = prev.previousElementSibling;
        if (prev && !prev.querySelector("input, select, button")) t = prev.textContent;
        node = node.parentElement; hops++;
      }
    }
    return norm(t.replace(/\*/g, " ").replace(/\b(select one|required)\b/gi, " "));
  }

  const DROPDOWN = 'button[aria-haspopup="listbox"], button[role="combobox"], div[role="combobox"][aria-haspopup="listbox"], div[role="combobox"][tabindex]';
  function customDropdowns() { return controls(DROPDOWN).filter((e) => !e.disabled && e.getAttribute("aria-disabled") !== "true"); }
  function searchInputs() { return controls(SEARCH_INPUT).filter((e) => !e.disabled && !e.readOnly); }

  function hasChoice(input) {
    const box = input.closest('[data-automation-id="multiSelectContainer"], [data-automation-id^="formField"]') || input.parentElement;
    if (!isEmpty(input) || (box && box.querySelector('[data-automation-id="selectedItem"], [data-automation-id="DELETE_charm"]'))) return true;
    // react-select (Greenhouse and many others) shows the chosen value beside the input.
    let up = input.parentElement;
    for (let i = 0; i < 4 && up; i++, up = up.parentElement) {
      if (up.querySelectorAll(SEARCH_INPUT).length > 1) break;      // reached a wrapper shared with another question
      if (up.querySelector('[class*="single-value"], [class*="singleValue"], [class*="multi-value"], [class*="multiValue"]')) return true;
    }
    return false;
  }

  function queue(kind, el, re, patterns, label, text) {
    if (!pending.some((p) => p.el === el)) pending.push({ kind, el, re, patterns, label, text });
  }

  // One question, answered in whichever form the page uses.
  function answerChoice(questionRe, patterns, groups, label, typed) {
    // Every control that asks this question gets the answer: the same
    // question can appear as a radio group and again as a dropdown.
    let done = false;
    controls("select").forEach((sel) => {
      if (questionRe.test(labelText(sel)) && fillSelect(sel, patterns)) done = true;
    });
    groups.forEach((g) => {
      if (questionRe.test(g.question) && fillRadio(g, patterns)) done = true;
    });
    customDropdowns().forEach((el) => {
      if (questionRe.test(customQuestion(el)) && isPlaceholder(el.textContent)) queue("list", el, questionRe, patterns, label || "answer");
    });
    searchInputs().forEach((el) => {
      if (questionRe.test(customQuestion(el)) && !hasChoice(el)) queue("search", el, questionRe, patterns, label || "answer", typed || "");
    });
    return done;
  }

  function visibleOptions(el) {
    const id = el.getAttribute("aria-controls") || el.getAttribute("aria-owns");
    const owned = id && document.getElementById(id);
    return Array.from((owned || document).querySelectorAll('[role="option"]')).filter(visible);
  }

  async function waitOptions(el, ms) {
    const end = Date.now() + (ms || 1500);
    while (Date.now() < end) {
      const o = visibleOptions(el);
      if (o.length) return o;
      await sleep(40);
    }
    return [];
  }

  function press(el, key) {
    el.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
    el.dispatchEvent(new KeyboardEvent("keyup", { key, bubbles: true }));
  }

  function clickLikeUser(el) {
    ["pointerdown", "mousedown", "pointerup", "mouseup", "click"].forEach((t) =>
      el.dispatchEvent(new MouseEvent(t, { bubbles: true, cancelable: true, view: window })));
  }

  async function choose(opts, patterns) {
    const i = pickByPatterns(opts.map((o) => norm(o.textContent)), patterns);
    if (i === -1) return false;
    clickLikeUser(opts[i]);
    await sleep(150);
    return true;
  }

  async function pickCustom(btn, patterns) {
    clickLikeUser(btn);
    const opts = await waitOptions(btn);
    const ok = opts.length && (await choose(opts, patterns));
    if (!ok) { press(btn, "Escape"); press(document.body, "Escape"); return false; }
    return !isPlaceholder(btn.textContent);
  }

  async function pickSearch(input, text, patterns) {
    input.focus();
    let opts = [];
    if (text) {
      setValue(input, text);
      press(input, "Enter");
      opts = await waitOptions(input, 1800);
    } else {
      // A Yes/No (or short) list drawn as a search box: open it like a person would.
      const control = input.closest('[class*="control"]') || input.parentElement || input;
      clickLikeUser(control);
      opts = await waitOptions(input, 800);
    }
    if (!opts.length) { press(input, "ArrowDown"); opts = await waitOptions(input, 800); }
    const ok = opts.length && (await choose(opts, patterns));
    if (!ok) { if (text) setValue(input, ""); press(input, "Escape"); press(document.body, "Escape"); return false; }
    return true;
  }

  // Runs the choices queued by run(). One at a time: opening a list closes
  // the others, and a pick (a country, say) can redraw later fields.
  RF.finishCustom = async function () {
    const done = [];
    const items = pending; pending = [];
    for (const it of items) {
      let el = it.el;
      if (!document.contains(el)) {
        const again = (it.kind === "list" ? customDropdowns() : searchInputs()).find((e) => it.re.test(customQuestion(e)));
        if (!again) continue;
        el = again;
      }
      let ok = false;
      try { ok = it.kind === "list" ? await pickCustom(el, it.patterns) : await pickSearch(el, it.text, it.patterns); } catch (e) { ok = false; }
      if (ok) {
        done.push(it.label);
        note("list", el, customQuestion(el), el.value || el.textContent, null);
      }
      await sleep(200);
    }
    return done;
  };

  // Questions still waiting for the person, so nothing is missed.
  RF.leftForYou = function () {
    const out = [];
    customDropdowns().forEach((el) => { if (isPlaceholder(el.textContent)) out.push(customQuestion(el)); });
    controls("select").forEach((sel) => { if (isPlaceholder(sel.selectedOptions[0]?.text || "")) out.push(labelText(sel)); });
    radioGroups().forEach((g) => { if (g.question && !g.radios.some(isOn)) out.push(g.question); });
    return Array.from(new Set(out.map((t) => t.trim()).filter((t) => t.length > 3).map((t) => (t.length > 100 ? t.slice(0, 97) + "..." : t)))).slice(0, 8);
  };

  const YES = [/^yes$/, /^yes[,.]? (i am|i do|i can|i will)\b(?!.*\b(but|not|however)\b)/];
  const NO = [/^no$/, /^no[,.]? (i am not|i do not|i don'?t|i will not)\b/];
  const yn = (v) => (v === "yes" ? YES : NO);

  // ---------- standard answers ----------

  const rx = (re, not) => ({ test: (t) => re.test(t) && !(not && not.test(t)) });
  const esc = (x) => String(x).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const Q = {
    over18: /\b(18|eighteen)\s+(years|or older|or over|yrs)|at least (18|eighteen)|(over|above|older than) (the age of )?(18|eighteen)|age of (18|eighteen)|legal (working )?age|minimum (working )?age/,
    prevEmp: /(previously|ever|formerly)\s+(been\s+)?(worked|an employee|employed|a (contractor|consultant))|worked (for|at|with) (this|our|the|us)\b|(current or )?former (employee|contractor)|employed by (us|this|our|the company)|employee of (this|our|the)/,
    relationship: rx(/personal relationship|related to (a |any )?(current )?(employee|team member)|family member.*(employed|works?)/, /government|public official/),
    restrict: /(agreement|obligation).*(restrict|limit)|non.?compete|restrictive covenant|restricts your ability/,
    govOfficial: rx(/government official|public official|politically exposed/, /related to|relative|family/),
    relatedOfficial: /(related to|relative of|family member of).*(government|public) official/,
    referral: /how did you (hear|find|learn)|how .*hear about|referral source|source of (your )?(application|referral)/,
    auth: rx(/(authori[sz]\w*|eligib\w*)\s+(to\s+|for\s+)?(work|employment)|(legally|lawfully)\s+(able|permitted|entitled|allowed|authori[sz]ed)?\s*(to\s+)?work|right\s+to\s+work|(permitted|allowed|legal right)\s+to\s+work|employment eligibility|work (legally|lawfully)/, /sponsor|(require|need)\w*\b.{0,40}\b(visa|immigration)/),
    citizen: rx(/(\bu\.?s\.?a?\.?|united states|american)\s+citizen|citizen(ship)?\s+of\s+the\s+(u\.?s\.?|united states)|are you a citizen\b/, /permanent resident|green card|visa|sponsor|authori[sz]ed|eligible/),
    background: /background\s+(check|screen|investigation)|(pre.?employment|criminal)\s+(check|screen)/,
    drugTest: /drug\s+(test|screen)|substance\s+(test|screen)/,
    travel: /(willing|able|comfortable|open)\s+to\s+travel|travel\s+(required|requirement)|travel up to|\d+\s*%\s*travel/,
    sponsor: /sponsor|(require|need)\w*\b.{0,40}\b(visa|immigration)/,
    relocate: /relocat|(willing|open|able)\s+to\s+mov(e|ing)/,
    salary: /(salary|compensation|pay)\s+(expectation|requirement|range|desired)|desired\s+(salary|compensation|pay)|(expected|minimum|target|annual)\s+(base\s+)?(salary|compensation|pay)|salary expectations?/,
    notice: /notice\s+period/,
    start: /(earliest|available|when\s+can\s+you).*start|start.*(earliest|availab)/,
    pronouns: /\bpronouns?\b/,
    location: /current location|currently (located|reside|live)|where are you (currently )?(located|based)|where do you (currently )?live/,
    workStates: /state\(?s?\)?.*(able|eligible|can|authori[sz]ed|permitted)\s+(to\s+)?work|which states?.*work/,
    confirm: /\b(confirm|certify|attest|acknowledge)\b.*\b(answers|information|statements|responses)\b.*\b(complete|accurate|true|correct)/,
  };

  // Digits only when the box is numeric ("$150,000" would be rejected there).
  function moneyFor(el, text) {
    const t = String(text || "");
    const numeric = el.type === "number" || /numeric|decimal/.test(el.getAttribute("inputmode") || "") || /\bannual\b|numbers only|digits/.test(labelText(el));
    if (numeric && /^\$?\s*[\d,\.]+\s*$/.test(t)) return t.replace(/[$,\s]/g, "").split(".")[0];
    return t;
  }

  // "$150,000", "150k", "150000": the yearly figure, or 0 when it is not one.
  function salaryAmount(text) {
    const m = String(text || "").replace(/,/g, "").match(/(\d+(?:\.\d+)?)\s*(k)?/i);
    if (!m) return 0;
    const n = parseFloat(m[1]) * (m[2] ? 1000 : 1);
    return n >= 10000 ? n : 0;
  }
  // Does a dropdown option like "$100,000 - $120,000", "$150,000+" or "Under $80,000" hold the amount?
  function inSalaryRange(optionText, amt) {
    const t = norm(optionText).replace(/,/g, "");
    const nums = [];
    t.replace(/\$?\s*(\d+(?:\.\d+)?)\s*(k|m)?\b/g, (_, n, u) => { nums.push(parseFloat(n) * (u === "k" ? 1000 : u === "m" ? 1e6 : 1)); return ""; });
    const big = nums.filter((n) => n >= 1000);
    if (big.length >= 2) return amt >= big[0] && amt <= big[1];
    if (big.length === 1) {
      if (/under|less than|below|up to|maximum|<|or less/.test(t)) return amt <= big[0];
      if (/\+|over|above|more than|at least|or more|minimum|>/.test(t)) return amt >= big[0];
    }
    return false;
  }
  RF.salaryAmount = salaryAmount;
  RF.inSalaryRange = inSalaryRange;

  function standardAnswers(a, groups, out) {
    const set = (key, label, re, yesExtra) => {
      const v = a[key];
      if (v !== "yes" && v !== "no") return;
      const pats = v === "yes" && yesExtra ? YES.concat(yesExtra) : yn(v);
      let done = answerChoice(re, pats, groups, label);
      // Some forms ask the same yes/no question in a free-text box
      // ("...require sponsorship? If so, please explain.").
      controls("textarea").forEach((el) => {
        const q = labelText(el);
        if (re.test(q) && /\?|explain|if so|yes or no/.test(q) && fillText(el, v === "yes" ? "Yes" : "No")) done = true;
      });
      if (done) out.push(label);
    };
    set("work_authorized_us", "work authorization", Q.auth);
    set("needs_sponsorship", "visa sponsorship", Q.sponsor);
    set("willing_to_relocate", "willing to relocate", Q.relocate);
    set("over_18", "18 or older", Q.over18);
    set("us_citizen", "US citizen", Q.citizen);
    set("background_check_ok", "background check", Q.background);
    set("drug_test_ok", "drug screening", Q.drugTest);
    set("willing_to_travel", "willing to travel", Q.travel);
    set("previously_employed", "worked here before", Q.prevEmp);
    set("has_employee_relationship", "relationship with an employee", Q.relationship);
    set("restrictive_agreement", "work restriction agreement", Q.restrict);
    set("government_official", "government official", Q.govOfficial);
    set("related_to_official", "related to an official", Q.relatedOfficial);
    set("confirm_accurate", "answers confirmed", Q.confirm, [/^i (agree|confirm|certify|accept|acknowledge)/, /^(agree|accept|confirm)/]);
    // A salary dropdown ("$100,000 - $120,000"): the range that holds the number.
    const amt = salaryAmount(a.salary_expectation);
    if (amt && answerChoice(Q.salary, [{ test: (t) => inSalaryRange(t, amt) }], groups, "salary range")) out.push("salary range");
    const text = (key, label, re, money) => {
      if (!a[key]) return;
      for (const el of controls(TEXT_INPUTS)) {
        if (re.test(labelText(el)) && fillText(el, money ? moneyFor(el, a[key]) : a[key])) { out.push(label); return; }
      }
    };
    text("salary_expectation", "salary expectation", Q.salary, true);
    text("work_states", "states you can work in", Q.workStates);
    text("notice_period", "notice period", Q.notice);
    text("earliest_start_date", "start date", Q.start);
    if (a.referral_source) {
      const v = norm(a.referral_source);
      text("referral_source", "how you heard about the job", Q.referral);
      if (answerChoice(Q.referral, [new RegExp("^" + esc(v) + "$"), new RegExp("\\b" + esc(v) + "\\b")], groups, "how you heard about the job", a.referral_source)) out.push("how you heard about the job");
    }
  }

  // ---------- optional self-identification ----------

  const DECLINE = /(decline|prefer not|do not wish|don'?t wish|do not want to|don'?t want to|choose not|not to (say|answer|disclose|identify|specify)|rather not)/;
  const EEO_Q = {
    gender: /\bgender\b/,
    race: /\b(race|ethnicity|racial)\b/,
    veteran: /\bveterans?\b/,
    disability: /\bdisabilit/,
    hispanic: /\bhispanic\b|\blatino\b/,
  };
  const EEO_OPTIONS = {
    gender: {
      "Man": [/^(male|man)$/, /^male\b/],
      "Woman": [/^(female|woman)$/, /^female\b/],
      "Non-binary": [/non.?binary/],
    },
    race: {
      "Asian": [/^asian/],
      "Black or African American": [/black|african american/],
      "Hispanic or Latino": [/hispanic|latin/],
      "White": [/^white|caucasian/],
      "Two or more races": [/two or more|multi.?racial/],
      "Native American or Alaska Native": [/american indian|native american|alaska/],
      "Native Hawaiian or Pacific Islander": [/pacific|hawaiian/],
      "Other": [/^other$/],
    },
    veteran: {
      "Yes": [/identify as one or more|^i am (a )?(protected )?veteran|^yes$/],
      "No": [/^(i am )?not a (protected )?veteran|^no$/],
    },
    hispanic: {
      "Yes": [/^yes\b/, /^hispanic or latino$/],
      "No": [/^no\b/, /^not hispanic/],
    },
    disability: {
      "Yes": [/^yes,? i (have|do)|^yes$/],
      "No": [/^no,? i (do not|don'?t|have no)|^no$/],
    },
  };

  function selfIdentification(eeo, groups, out) {
    Object.keys(EEO_Q).forEach((key) => {
      const v = eeo[key];
      if (!v) return; // blank: leave the question to the person
      const patterns = v === "Decline to answer" ? [DECLINE] : (EEO_OPTIONS[key][v] || []);
      if (!patterns.length) return;
      const label = key === "race" ? "race/ethnicity" : key;
      if (answerChoice(EEO_Q[key], patterns, groups, label)) out.push(label);
    });
  }

  // ---------- work history and education ----------

  const WORK_TITLE = /^(job\s*)?title$|^position( title)?$|^role$|(current|most recent|previous).*(title|position)/;
  const WORK_COMPANY = /^(current |most recent |previous )?(company|employer)( name)?$|^organi[sz]ation( name)?$/;
  const SCHOOL = /^(school|university|college|institution)( name)?$|^school or university$/;
  const DEGREE = /^degree( type)?$|^level of education$/;
  const FIELD = /^(field of study|major|discipline|area of study)$/;
  const START = /^(start|from)( date)?(\s*\(.*\))?$|start date/;
  const END = /^(end|to)( date)?(\s*\(.*\))?$|end date/;
  const DESC = /(description|responsibilit|summary|duties|what you did)/;

  function byLabel(re, scope) {
    return Array.from((scope || document).querySelectorAll(TEXT_INPUTS + ", select")).filter((el) => visible(el) && re.test(labelText(el)));
  }

  // The block (one job or one school) a field belongs to: the largest
  // ancestor that holds only that one entry's fields, not another entry's
  // and not the other section's.
  function blockOf(el, ownRe, otherRe) {
    let best = el.parentElement, node = el.parentElement, hops = 0;
    while (node && node !== document.body && hops < 8) {
      const own = byLabel(ownRe, node).length;
      const other = byLabel(otherRe, node).length;
      const n = node.querySelectorAll("input, select, textarea").length;
      if (own > 1 || other > 0 || n > 24) break;
      best = node; node = node.parentElement; hops++;
    }
    return best;
  }

  function monthYear(str) {
    const m = String(str || "").match(/([A-Za-z]{3,9})\.?\s+(\d{4})|(\d{1,2})[\/-](\d{4})|(\d{4})/);
    if (!m) return null;
    const months = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];
    if (m[1]) { const mi = months.indexOf(m[1].slice(0, 3).toLowerCase()); return { month: mi + 1, year: Number(m[2]) }; }
    if (m[3]) return { month: Number(m[3]), year: Number(m[4]) };
    return { month: 0, year: Number(m[5]) };
  }

  // Workday-style dates are separate month / day / year boxes that look like one
  // "MM/DD/YYYY" field. Finds them from any box in the group.
  function dateSegments(el) {
    let n = el;
    for (let i = 0; n && i < 6; i++, n = n.parentElement) {
      const seg = Array.from(n.querySelectorAll('input[data-automation-id*="dateSection"]'));
      if (seg.length >= 2) {
        const by = (w) => seg.find((x) => (x.getAttribute("data-automation-id") || "").toLowerCase().includes(w));
        return { month: by("month"), day: by("day"), year: by("year") };
      }
    }
    return null;
  }

  function dateFor(el, str) {
    const d = monthYear(str);
    if (!d) return str || "";
    const hint = norm((el.getAttribute("placeholder") || "") + " " + (el.getAttribute("aria-label") || ""));
    const mm = d.month ? String(d.month).padStart(2, "0") : "";
    if (/mm\s*[\/-]\s*yyyy/.test(hint)) return mm ? `${mm}/${d.year}` : "";
    if (/^yyyy$|\byyyy\b(?!.*mm)/.test(hint)) return String(d.year);
    if (/month/.test(hint) && /year/.test(hint)) return mm ? `${mm}/${d.year}` : String(d.year);
    return str;
  }

  function fillBlock(block, pairs, out, label) {
    let any = false;
    pairs.forEach(([re, value, isDate]) => {
      if (!value) return;
      const el = byLabel(re, block).find((x) => x.tagName !== "SELECT" && isEmpty(x));
      if (!el) return;
      const seg = isDate ? dateSegments(el) : null;
      const d = seg && monthYear(value);
      if (d && seg.year && (seg.month || !d.month)) {
        if (seg.month && d.month && isEmpty(seg.month)) { setValue(seg.month, String(d.month).padStart(2, "0")); any = true; }
        if (isEmpty(seg.year)) { setValue(seg.year, String(d.year)); any = true; }
        return;
      }
      if (fillText(el, isDate ? dateFor(el, value) : value)) any = true;
    });
    if (any) out.push(label);
  }

  // "B.S. in Accounting" -> the option a form calls "Bachelor's" or "Bachelors".
  function degreePatterns(text) {
    const t = norm(text).replace(/\./g, "");
    const raw = [new RegExp("^" + esc(t) + "$"), new RegExp("^" + esc(t) + "\\b")];
    let lvl = [];
    if (/\b(phd|doctor\w*|dphil|edd)\b/.test(t)) lvl = [/^doctor/, /doctor/, /ph\.?d/];
    else if (/\b(masters?|ms|msc|ma|mba|meng|mphil|mtech|mcom)\b/.test(t)) lvl = [/^master/, /master/, /graduate degree/];
    else if (/\b(bachelors?|bs|bsc|ba|beng|btech|bcom|bba|undergraduate)\b/.test(t)) lvl = [/^bachelor/, /bachelor/, /undergraduate/];
    else if (/\b(associates?|aa|aas)\b/.test(t)) lvl = [/^associate/, /associate/];
    else if (/\b(diploma|ond|hnd|certificate)\b/.test(t)) lvl = [/diploma/, /certificate/];
    else if (/\b(high school|ged|secondary)\b/.test(t)) lvl = [/high school/, /ged/];
    return lvl.concat(raw);
  }
  RF.degreePatterns = degreePatterns;

  function degreeChoice(block, degree, out, n) {
    const pats = degreePatterns(degree);
    let done = false;
    Array.from(block.querySelectorAll("select")).forEach((sel) => {
      if (visible(sel) && DEGREE.test(labelText(sel)) && fillSelect(sel, pats)) done = true;
    });
    Array.from(block.querySelectorAll(DROPDOWN)).forEach((el) => {
      if (visible(el) && DEGREE.test(customQuestion(el)) && isPlaceholder(el.textContent)) queue("list", el, DEGREE, pats, `degree ${n}`);
    });
    if (done) out.push(`degree ${n}`);
  }

  function history(p, out) {
    // Jobs: the Nth job-title field gets the Nth entry (most recent first).
    // Fields that already have text are skipped, so pressing Autofill again
    // after adding another block fills the new block with the next entry.
    byLabel(WORK_TITLE).filter((x) => x.tagName !== "SELECT").forEach((titleEl, i) => {
      const w = p.work[i];
      if (!w) return;
      const block = blockOf(titleEl, WORK_TITLE, SCHOOL);
      fillBlock(block, [
        [WORK_TITLE, w.title], [WORK_COMPANY, w.company],
        [START, w.start, true], [END, w.current ? "" : w.end, true],
        [DESC, w.summary],
      ], out, `job ${i + 1}`);
    });
    byLabel(SCHOOL).filter((x) => x.tagName !== "SELECT").forEach((schoolEl, i) => {
      const e = p.education[i];
      if (!e) return;
      const block = blockOf(schoolEl, SCHOOL, WORK_TITLE);
      fillBlock(block, [
        [SCHOOL, e.school], [DEGREE, e.degree], [FIELD, e.field],
        [START, e.start, true], [END, e.end, true],
      ], out, `school ${i + 1}`);
      if (e.degree) degreeChoice(block, e.degree, out, i + 1);
    });
  }

  // ---------- saved answers ----------

  const STOP = new Set("a an the to of in on at for and or you your do does did are is be it this that with we our us please tell describe about".split(" "));

  function tokens(s) {
    return new Set(norm(s).replace(/[^a-z0-9 ]/g, " ").split(" ").filter((w) => w.length > 2 && !STOP.has(w)));
  }

  function similar(a, b) {
    const A = tokens(a), B = tokens(b);
    if (A.size < 2 || B.size < 2) return false;
    let hit = 0;
    A.forEach((w) => { if (B.has(w)) hit++; });
    return hit / Math.min(A.size, B.size) >= 0.75 && hit / Math.max(A.size, B.size) >= 0.5;
  }

  function savedAnswers(list, out) {
    if (!list || !list.length) return;
    controls("textarea, " + TEXT_INPUTS).forEach((el) => {
      if (!isEmpty(el) || el.disabled) return;
      const label = labelText(el);
      if (label.length < 8) return;
      const hit = list.find((qa) => similar(label, qa.question));
      if (hit && fillText(el, hit.answer)) out.push("saved answer");
    });
  }

  // A saved answer also answers a question that is a list of choices (a
  // dropdown or radio buttons), but only when it points at exactly one
  // option: the same text, yes or no, or a phrase only one option contains.
  // Anything less clear is left for the person. Never a guess.
  function tidyAnswer(answer) {
    return norm(answer).replace(/[.!\s]+$/, "");
  }

  function choicePatterns(answer) {
    const a = tidyAnswer(answer);
    if (!a || a.length > 80) return [];
    const list = [{ test: (t) => t === a }];
    if (a === "yes" || a === "no") list.push(...yn(a));
    return list;
  }

  function choiceIndex(texts, answer) {
    const a = tidyAnswer(answer);
    if (!a || a.length > 80) return -1;
    const real = (t) => t && !isPlaceholder(t);
    const exact = texts.map((t, i) => (real(t) && t === a ? i : -1)).filter((i) => i !== -1);
    if (exact.length === 1) return exact[0];
    if (exact.length > 1) return -1;
    if (a === "yes" || a === "no") {
      const i = pickByPatterns(texts, yn(a));
      return i !== -1 && real(texts[i]) ? i : -1;
    }
    if (a.length < 3) return -1;
    const re = new RegExp("(^|[^a-z0-9])" + esc(a) + "([^a-z0-9]|$)");
    const part = texts.map((t, i) => (real(t) && re.test(t) ? i : -1)).filter((i) => i !== -1);
    return part.length === 1 ? part[0] : -1;
  }

  function savedChoices(list, groups, out) {
    if (!list || !list.length) return;
    const find = (question) => (question && question.length >= 8 ? list.find((qa) => similar(question, qa.question)) : null);
    controls("select").forEach((sel) => {
      if (sel.disabled) return;
      if (sel.value && !isPlaceholder(sel.selectedOptions[0]?.text || "")) return;
      const hit = find(labelText(sel));
      if (!hit) return;
      const i = choiceIndex(Array.from(sel.options).map((o) => norm(o.text)), hit.answer);
      if (i === -1) return;
      const before = sel.value;
      setSelect(sel, sel.options[i].value);
      note("choice", sel, labelText(sel), sel.options[i].text, () => setSelect(sel, before));
      out.push("saved answer");
    });
    groups.forEach((g) => {
      if (g.radios.some(isOn)) return;
      const hit = find(g.question);
      if (!hit) return;
      const i = choiceIndex(g.texts, hit.answer);
      if (i === -1) return;
      pickRadio(g, i);
      out.push("saved answer");
    });
    customDropdowns().forEach((el) => {
      if (!isPlaceholder(el.textContent)) return;
      const q = customQuestion(el);
      const hit = find(q);
      const patterns = hit ? choicePatterns(hit.answer) : [];
      if (patterns.length) queue("list", el, { test: (t) => similar(t, hit.question) }, patterns, "saved answer");
    });
  }

  // ---------- attaching the resume file ----------

  // File inputs are usually hidden behind a styled button, so visibility is
  // not required here. The text around the input says what it is for.
  // Some sites (Dice among them) build their forms from web components, so
  // the input sits inside a shadow root that document.querySelectorAll skips.
  function deepAll(selector, root, depth) {
    const out = Array.from((root || document).querySelectorAll(selector));
    if ((depth || 0) > 6) return out;
    (root || document).querySelectorAll("*").forEach((el) => {
      if (el.shadowRoot) out.push(...deepAll(selector, el.shadowRoot, (depth || 0) + 1));
    });
    return out;
  }

  function fileInputs() {
    return deepAll('input[type="file"]').filter((el) => !el.disabled);
  }

  function contextOf(el) {
    let box = el.closest("div, fieldset, section, li, label") || el.parentElement;
    if (!box && el.getRootNode && el.getRootNode().host) box = el.getRootNode().host;
    return norm(labelText(el) + " " + (el.name || "") + " " + (el.id || "") + " " + (box ? box.textContent : "").slice(0, 300));
  }

  function acceptsFile(el, file) {
    const accept = norm(el.getAttribute("accept"));
    if (!accept) return true;
    const ext = "." + file.name.split(".").pop().toLowerCase();
    return accept.split(",").map((x) => x.trim()).some((a) => a === ext || a === file.type || (a.endsWith("/*") && file.type.startsWith(a.slice(0, -1))));
  }

  const RESUME_CTX = /\b(resume|r[eé]sum[eé]|cv|curriculum)\b/;
  const OTHER_CTX = /(cover\s*letter|transcript|portfolio|writing sample|photo|picture|certificate|reference|license)/;

  // The input meant for a resume, or null. A single unlabeled upload field is
  // taken to be the resume only when nothing nearby says it is something else.
  function resumeInput(file, replace) {
    // A box that already holds a file is left alone, except one this extension
    // filled itself when the person asks for the tailored resume instead.
    const free = (el) => !(el.files && el.files.length) || (replace && el.dataset.riseplyAttached === "1");
    const inputs = fileInputs().filter((el) => free(el) && acceptsFile(el, file));
    const labeled = inputs.find((el) => { const c = contextOf(el); return RESUME_CTX.test(c) && !/cover\s*letter/.test(labelText(el)); });
    if (labeled) return labeled;
    const all = fileInputs();
    if (all.length === 1 && inputs.length === 1 && !OTHER_CTX.test(contextOf(inputs[0]))) return inputs[0];
    return null;
  }

  // Upload areas with no file input in the page (the input is only made when
  // you click): the drag-and-drop area itself. Found by what it says, e.g.
  // "Upload your resume", and only when its words are about a resume.
  const DROP_TEXT = /(upload|attach|drop|drag|add)\b[^.]{0,40}\b(resume|r[eé]sum[eé]|cv)\b/;
  function dropZones() {
    const hits = deepAll("div, section, label, button, span, p, a").filter((el) => {
      if (!visible(el)) return false;
      const t = norm(el.textContent);
      if (t.length > 160 || !DROP_TEXT.test(t) || /cover\s*letter/.test(t)) return false;
      // the smallest element that says it: skip it if a child says it too
      return !Array.from(el.children).some((c) => visible(c) && DROP_TEXT.test(norm(c.textContent)));
    });
    return hits;
  }

  RF.hasResumeInput = function () { return fileInputs().length > 0 || dropZones().length > 0; };

  function fileFrom(payload) {
    const bin = atob(payload.data);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return new File([bytes], payload.filename, { type: payload.content_type });
  }

  // Same as dropping the file onto the upload area by hand. Counted as done
  // only when the page then shows the file's name, so a drop the site ignored
  // is reported honestly.
  async function dropResume(payload) {
    const zones = dropZones();
    if (!zones.length) return false;
    const file = fileFrom(payload);
    const zone = zones[0];
    const dt = new DataTransfer();
    dt.items.add(file);
    const before = norm(document.body.innerText);
    for (const type of ["dragenter", "dragover", "drop"]) {
      zone.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: dt }));
      await sleep(60);
    }
    for (let i = 0; i < 12; i++) {
      await sleep(150);
      const now = norm(document.body.innerText);
      if (now.includes(norm(file.name)) || (now !== before && !DROP_TEXT.test(norm(zone.textContent)))) return true;
    }
    return false;
  }

  // The file-input way first; the drop way when the page has no input.
  RF.attachResumeAsync = async function (payload, opts) {
    if (RF.attachResume(payload, opts)) return true;
    if (fileInputs().length && !dropZones().length) return false;
    try { return await dropResume(payload); } catch (e) { return false; }
  };

  // `data` is base64 from the Riseply server. Chrome lets a page script give a
  // file input a file built in memory (the same thing a drag-and-drop does).
  RF.attachResume = function (payload, opts) {
    try {
      const bin = atob(payload.data);
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      const file = new File([bytes], payload.filename, { type: payload.content_type });
      const input = resumeInput(file, !!(opts && opts.replace));
      if (!input) return false;
      const dt = new DataTransfer();
      dt.items.add(file);
      input.files = dt.files;
      input.dataset.riseplyAttached = "1";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.dispatchEvent(new Event("change", { bubbles: true }));
      return true;
    } catch (e) {
      return false;
    }
  };


  // ---------- site login and moving on ----------

  function loginFields() {
    const pws = controls('input[type="password"]').filter((e) => !e.disabled);
    // Two password boxes means "create an account", which is never filled.
    if (pws.length !== 1) return null;
    const pw = pws[0];
    let scope = pw.form || pw.parentElement;
    for (let i = 0; i < 4 && scope && scope !== document.body; i++) {
      if (scope.querySelectorAll("input").length > 1) break;
      scope = scope.parentElement;
    }
    scope = scope || document;
    const before = Array.from(scope.querySelectorAll('input:not([type]), input[type="text"], input[type="email"]'))
      .filter((e) => visible(e) && !e.disabled && !e.readOnly)
      .filter((e) => e.compareDocumentPosition(pw) & Node.DOCUMENT_POSITION_FOLLOWING);
    return { pw, user: before.length ? before[before.length - 1] : null, scope };
  }

  // A "create account" step: two password boxes. Never filled with a saved
  // login; only by the explicit sign-up helper below.
  function signupFields() {
    const pws = controls('input[type="password"]').filter((e) => !e.disabled && visible(e));
    if (pws.length !== 2) return null;
    const before = Array.from(document.querySelectorAll('input:not([type]), input[type="text"], input[type="email"]'))
      .filter((e) => visible(e) && !e.disabled && !e.readOnly)
      .filter((e) => e.compareDocumentPosition(pws[0]) & Node.DOCUMENT_POSITION_FOLLOWING);
    return { pw: pws[0], confirm: pws[1], user: before.length ? before[before.length - 1] : null };
  }
  // The site's own "Create Account" link or button on a sign-in step.
  const CREATE_BTN = /^(create (an )?account|sign ?up|register|create one)$/;
  RF.findCreateAccount = function () {
    const el = clickables().find((e) => CREATE_BTN.test(buttonText(e).toLowerCase()));
    return el ? { el, label: buttonText(el) } : null;
  };
  RF.hasSignup = function () { return !!signupFields(); };
  RF.fillSignup = function (cred) {
    const f = signupFields();
    const out = [];
    if (!f || !cred) return out;
    if (f.user && cred.username && fillText(f.user, cred.username)) out.push("email");
    if (cred.password && fillText(f.pw, cred.password)) {
      out.push("password");
      if (fillText(f.confirm, cred.password)) out.push("confirm password");
    }
    return out;
  };
  RF.generatePassword = function (len) {
    const sets = ["ABCDEFGHJKLMNPQRSTUVWXYZ", "abcdefghijkmnopqrstuvwxyz", "23456789", "!@#$%*?-_"];
    const n = Math.max(len || 16, 12);
    const rnd = (m) => { const a = new Uint32Array(1); let x; do { crypto.getRandomValues(a); x = a[0]; } while (x >= 4294967296 - (4294967296 % m)); return x % m; };
    const all = sets.join("");
    const chars = sets.map((s) => s[rnd(s.length)]);
    while (chars.length < n) chars.push(all[rnd(all.length)]);
    for (let i = chars.length - 1; i > 0; i--) { const j = rnd(i + 1); [chars[i], chars[j]] = [chars[j], chars[i]]; }
    return chars.join("");
  };

  RF.hasLogin = function () {
    return !!loginFields();
  };

  RF.fillLogin = function (cred) {
    const f = loginFields();
    const out = [];
    if (!f || !cred) return out;
    if (f.user && cred.username && fillText(f.user, cred.username)) out.push("username");
    if (cred.password && fillText(f.pw, cred.password)) out.push("password");
    return out;
  };

  const SUBMIT_BTN = /^(submit|submit application|submit your application|send application)$/;
  const LOGIN_BTN = /^(log ?in|sign ?in)$/;
  const NEXT_BTN = /^(next|next step|next page|continue|continue application|save (and|&) continue|proceed)$/;

  function buttonText(el) {
    return norm(el.value || el.getAttribute("aria-label") || el.textContent).replace(/[→›»>]+$/, "").trim();
  }

  function clickables() {
    return Array.from(document.querySelectorAll('button, a, [role="button"], input[type="submit"], input[type="button"]'))
      .filter((e) => visible(e) && !e.disabled && e.getAttribute("aria-disabled") !== "true");
  }

  // The control that moves a form on a step: "Log in" on a sign-in page,
  // otherwise "Next" or "Continue". Never a final Submit.
  RF.findAdvance = function () {
    const f = loginFields();
    const all = clickables();
    if (f) {
      const l = all.find((e) => LOGIN_BTN.test(buttonText(e)));
      if (l) return { el: l, label: buttonText(l), kind: "login" };
    }
    const n = all.find((e) => NEXT_BTN.test(buttonText(e)));
    if (n) return { el: n, label: buttonText(n), kind: "next" };
    const sub = all.find((e) => SUBMIT_BTN.test(buttonText(e)));
    return sub ? { el: sub, label: buttonText(sub), kind: "submit" } : null;
  };

  // ---------- address, phone, signature date ----------

  const STATES = "AL Alabama,AK Alaska,AZ Arizona,AR Arkansas,CA California,CO Colorado,CT Connecticut,DE Delaware,DC District of Columbia,FL Florida,GA Georgia,HI Hawaii,ID Idaho,IL Illinois,IN Indiana,IA Iowa,KS Kansas,KY Kentucky,LA Louisiana,ME Maine,MD Maryland,MA Massachusetts,MI Michigan,MN Minnesota,MS Mississippi,MO Missouri,MT Montana,NE Nebraska,NV Nevada,NH New Hampshire,NJ New Jersey,NM New Mexico,NY New York,NC North Carolina,ND North Dakota,OH Ohio,OK Oklahoma,OR Oregon,PA Pennsylvania,RI Rhode Island,SC South Carolina,SD South Dakota,TN Tennessee,TX Texas,UT Utah,VT Vermont,VA Virginia,WA Washington,WV West Virginia,WI Wisconsin,WY Wyoming".split(",").map((x) => [x.slice(0, 2), x.slice(3)]);

  function statePatterns(v) {
    const t = norm(v);
    const hit = STATES.find(([ab, name]) => ab.toLowerCase() === t || name.toLowerCase() === t);
    const names = hit ? [hit[0].toLowerCase(), hit[1].toLowerCase()] : [t];
    return names.map((n) => new RegExp("^" + esc(n) + "$")).concat(names.map((n) => new RegExp("^" + esc(n) + "\\b")));
  }

  function countryPatterns(v) {
    const t = norm(v);
    const us = /^(us|usa|u\.s\.a?\.?|united states( of america)?)$/.test(t);
    const base = us ? ["united states of america", "united states", "usa"] : [t];
    return base.map((n) => new RegExp("^" + esc(n) + "$")).concat(base.map((n) => new RegExp("^" + esc(n) + "\\b")), us ? [/\(\+1\)/] : []);
  }

  function textByLabel(re, value) {
    if (!value) return false;
    for (const el of controls(TEXT_INPUTS)) {
      if (re.test(labelText(el)) && fillText(el, value)) return true;
    }
    return false;
  }

  function contactAnswers(c, groups, out) {
    // Country first: a country can change which other fields the page shows.
    if (c.country && answerChoice(/^country( ?\/ ?region)?$/, countryPatterns(c.country), groups, "country", c.country)) out.push("country");
    else if (c.country && textByLabel(/^country( ?\/ ?region)?$/, c.country)) out.push("country");
    if (textByLabel(/^(street )?address( line)?( 1| one)?$|^street( address)?$|^address 1$/, c.address_line1)) out.push("address");
    if (textByLabel(/^(address line 2|apartment|apt|suite|unit)\b|address( line)? (2|two)$/, c.address_line2)) out.push("address line 2");
    if (textByLabel(/^(city|town)( ?\/ ?(city|town))?$/, c.city)) out.push("city");
    if (c.state) {
      const re = /^(state|province)( ?\/ ?(state|province|territory|region))*$/;
      if (answerChoice(re, statePatterns(c.state), groups, "state")) out.push("state");
      else if (textByLabel(re, c.state)) out.push("state");
    }
    if (textByLabel(/\b(zip|postal)\b( code)?/, c.postal_code)) out.push("postal code");
    const where = [c.city, c.state].filter(Boolean).join(", ");
    if (where) for (const el of controls(TEXT_INPUTS)) {
      if (Q.location.test(labelText(el)) && fillText(el, where)) { out.push("current location"); break; }
    }
    const type = c.phone_type || "Mobile";
    const typePats = [new RegExp("^" + esc(norm(type)) + "\\b")].concat(type === "Mobile" ? [/cell/] : []);
    const typeLabel = c.phone_type ? "phone type" : "phone type (Mobile by default)";
    if (answerChoice(/phone (device )?type|device type/, typePats, groups, typeLabel)) out.push(typeLabel);
    if (c.country && answerChoice(/(country|phone|dial\w*)\s*(phone )?code|^country phone/, countryPatterns(c.country), groups, "phone country code", c.country)) out.push("phone country code");
  }

  // The "Date" next to a name on self-identification forms: today.
  function signatureDate(out) {
    const d = new Date();
    const mm = String(d.getMonth() + 1).padStart(2, "0"), dd = String(d.getDate()).padStart(2, "0"), yyyy = String(d.getFullYear());
    const plain = (e) => norm(labelText(e)).replace(/\brequired\b/g, "").trim();
    const SIGN_DATE = /^(today'?s |signature |signed )?date( signed)?( \(?mm ?\/ ?dd ?\/ ?yyyy\)?)?$/;
    for (const el of controls("input")) {
      if (el.disabled || el.readOnly || !isEmpty(el) || !SIGN_DATE.test(plain(el))) continue;
      if (el.type === "date") { setValue(el, `${yyyy}-${mm}-${dd}`); out.push("date"); return; }
      const seg = dateSegments(el);
      if (seg && seg.month && seg.day && seg.year) {
        setValue(seg.month, mm); setValue(seg.day, dd); setValue(seg.year, yyyy); out.push("date"); return;
      }
      const hint = norm(el.getAttribute("placeholder") || "");
      const val = /dd\s*[\/-]\s*mm/.test(hint) ? `${dd}/${mm}/${yyyy}` : /yyyy\s*[-\/]\s*mm/.test(hint) ? `${yyyy}-${mm}-${dd}` : `${mm}/${dd}/${yyyy}`;
      setValue(el, val); out.push("date"); return;
    }
  }

  // ---------- languages ----------

  const LANG_Q = /^language$/;
  const LEVEL_Q = /^(level|language level|proficiency|language proficiency|proficiency level)$/;

  function inOrder(list) {
    return list.sort((a, b) => (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1));
  }
  function levelPatterns(level) {
    const t = norm(level);
    const pats = [new RegExp("^" + esc(t) + "$"), new RegExp("\\b" + esc(t) + "\\b")];
    if (/native|bilingual|mother/.test(t)) pats.push(/native|bilingual/, /fluent|proficient|full/);
    else if (/fluent|advanced|proficient|full/.test(t)) pats.push(/fluent|advanced|proficient|full/);
    else if (/intermediate|conversational|professional working/.test(t)) pats.push(/intermediate|conversational|professional/);
    else if (/basic|beginner|elementary/.test(t)) pats.push(/basic|beginner|elementary/);
    return pats;
  }
  function languages(list, out) {
    if (!list || !list.length) return;
    const asking = (re) => inOrder(
      controls("select").filter((e) => visible(e) && re.test(labelText(e)))
        .concat(customDropdowns().filter((e) => re.test(customQuestion(e)))));
    const langs = asking(LANG_Q), levels = asking(LEVEL_Q);
    const boxes = inOrder(controls('input[type="checkbox"]').filter((e) => visible(e) && /fluent/.test(labelText(e))));
    const put = (el, re, pats, label) => {
      if (el.tagName === "SELECT") return fillSelect(el, pats);
      if (isPlaceholder(el.textContent)) queue("list", el, re, pats, label);
      return false;
    };
    list.forEach((l, i) => {
      let any = false;
      if (langs[i] && l.language) {
        const t = norm(l.language);
        any = put(langs[i], LANG_Q, [new RegExp("^" + esc(t) + "$"), new RegExp("^" + esc(t) + "\\b")], "language") || any;
      }
      if (levels[i] && l.level) any = put(levels[i], LEVEL_Q, levelPatterns(l.level), "language level") || any;
      const cb = boxes[i];
      if (cb && l.fluent && !cb.checked && !cb.disabled) {
        cb.click();
        note("check", cb, labelText(cb), "checked", () => { if (cb.checked) cb.click(); });
        any = true;
      }
      if (any) out.push(`language ${i + 1}`);
    });
  }

  // ---------- entry point ----------

  RF.run = function (profile) {
    const p = profile || {};
    const out = [];
    pending = [];
    const groups = radioGroups();
    contactAnswers(p.contact || {}, groups, out);
    standardAnswers(p.answers || {}, groups, out);
    selfIdentification(p.eeo || {}, groups, out);
    signatureDate(out);
    history({ work: p.work || [], education: p.education || [] }, out);
    languages(p.languages || [], out);
    savedAnswers(p.saved_answers || [], out);
    savedChoices(p.saved_answers || [], groups, out);
    return { filled: out };
  };

  // Start of an Autofill press: forget the last one's changes.
  RF.resetChanges = function () { changes = []; };

  // Lets the page script record a change it made itself (name, email, phone).
  RF.record = function (el, label, value, before) {
    note("text", el, label, value, () => (el.tagName === "SELECT" ? setSelect(el, before) : setValue(el, before)));
  };

  // For the review list: what was filled, in which question.
  RF.changes = function () {
    return changes.map((c) => ({ kind: c.kind, label: c.label, value: c.value, undoable: !!c.undo }));
  };

  // Puts every text box, dropdown and radio button back to how it was.
  // Pick-from-a-list widgets can't be reset from here; they are counted so
  // the person knows to change them by hand.
  RF.undo = function () {
    let undone = 0, manual = 0;
    changes.forEach((c) => {
      if (!c.undo) { manual++; return; }
      try { c.undo(); undone++; } catch (e) { manual++; }
    });
    changes = [];
    return { undone, manual };
  };

  RF.isEmptyProfile = function (p) {
    if (!p) return true;
    const a = Object.values(p.answers || {}).some(Boolean);
    const e = Object.values(p.eeo || {}).some(Boolean);
    const c = Object.values(p.contact || {}).some(Boolean);
    return !(a || e || c || (p.work || []).length || (p.education || []).length || (p.languages || []).length || (p.saved_answers || []).length);
  };

  RF.setText = setValue;
  window.RisePlyFill = RF;
})();
