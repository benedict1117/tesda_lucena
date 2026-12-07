/* Month calendar for batches, deadlines and events. Data comes live from the server (calendar/events/). */
(function () {
  "use strict";
  var root = document.querySelector("[data-calendar]");
  if (!root) return;

  var MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  var DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  var grid = root.querySelector("[data-cal-grid]");
  var title = root.querySelector("[data-cal-title]");
  var status = root.querySelector("[data-cal-status]");
  var modal = root.querySelector("[data-cal-modal]");
  var detail = root.querySelector("[data-cal-detail]");
  var view = new Date();
  view = new Date(view.getFullYear(), view.getMonth(), 1);
  var ticket = 0;
  var lastFocus = null;

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }
  function pad(n) { return (n < 10 ? "0" : "") + n; }
  function iso(d) { return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()); }

  function gridStart() {
    var d = new Date(view.getFullYear(), view.getMonth(), 1);
    d.setDate(1 - d.getDay());
    return d;
  }

  function filters() {
    var params = {};
    root.querySelectorAll("[data-cal-filter]").forEach(function (f) {
      var name = f.dataset.calFilter;
      if (f.type === "checkbox") { if (f.checked) params[name] = f.value; }
      else if (f.value) params[name] = f.value;
    });
    return params;
  }

  function load() {
    var start = gridStart();
    var end = new Date(start);
    end.setDate(end.getDate() + 41);
    var params = filters();
    params.start = iso(start);
    params.end = iso(end);
    var qs = Object.keys(params).map(function (k) { return encodeURIComponent(k) + "=" + encodeURIComponent(params[k]); }).join("&");
    var mine = ++ticket;
    title.textContent = MONTHS[view.getMonth()] + " " + view.getFullYear();
    status.textContent = "Loading…";
    grid.classList.add("loading");
    fetch(root.dataset.eventsUrl + "?" + qs, { headers: { "Accept": "application/json" }, credentials: "same-origin" })
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then(function (data) {
        if (mine !== ticket) return; // an older request finished late
        render(data.events || [], start);
        status.textContent = data.events && data.events.length ? "" : "Nothing scheduled in this view.";
      })
      .catch(function () {
        if (mine !== ticket) return;
        render([], start);
        status.textContent = "Could not load the calendar. Check your connection and try again.";
      })
      .then(function () { if (mine === ticket) grid.classList.remove("loading"); });
  }

  function render(events, start) {
    var byDay = {};
    events.forEach(function (e) { (byDay[e.date] = byDay[e.date] || []).push(e); });
    grid.textContent = "";
    DAYS.forEach(function (d) { grid.appendChild(el("div", "cal-dow", d)); });
    var todayIso = iso(new Date());
    for (var i = 0; i < 42; i++) {
      var day = new Date(start);
      day.setDate(start.getDate() + i);
      var key = iso(day);
      var cell = el("div", "cal-cell");
      cell.setAttribute("role", "gridcell");
      if (day.getMonth() !== view.getMonth()) cell.classList.add("other");
      if (key === todayIso) cell.classList.add("today");
      cell.appendChild(el("span", "cal-num", day.getDate()));
      var list = byDay[key] || [];
      list.slice(0, 3).forEach(function (ev) { cell.appendChild(chip(ev)); });
      if (list.length > 3) {
        var more = el("button", "cal-more", "+" + (list.length - 3) + " more");
        more.type = "button";
        more.addEventListener("click", (function (k, l) { return function () { showDay(k, l); }; })(key, list));
        cell.appendChild(more);
      }
      grid.appendChild(cell);
    }
  }

  function chip(ev) {
    var b = el("button", "cal-chip t-" + ev.type + (ev.mine ? " mine" : ""), ev.title);
    b.type = "button";
    b.title = ev.title;
    b.addEventListener("click", function () { showDetail(ev); });
    return b;
  }

  function row(dl, label, value) {
    if (!value && value !== 0) return;
    dl.appendChild(el("dt", null, label));
    dl.appendChild(el("dd", null, value));
  }

  function link(href, text, cls) {
    var a = el("a", cls || "btn btn-primary btn-sm", text);
    a.href = href;
    return a;
  }

  function open(focusTarget) {
    if (modal.hidden) lastFocus = document.activeElement;
    modal.hidden = false;
    requestAnimationFrame(function () { modal.classList.add("open"); });
    document.body.classList.add("modal-open");
    (focusTarget || modal.querySelector("[data-cal-close]")).focus();
  }

  function close() {
    modal.classList.remove("open");
    document.body.classList.remove("modal-open");
    setTimeout(function () { modal.hidden = true; }, 180);
    if (lastFocus && lastFocus.focus) lastFocus.focus();
  }

  function showDetail(ev) {
    detail.textContent = "";
    var head = el("div", "cal-detail-head");
    head.appendChild(el("span", "dot t-" + ev.type));
    var h = el("h3", null, ev.title);
    h.id = "cal-modal-title";
    head.appendChild(h);
    detail.appendChild(head);
    var when = new Date(ev.date + "T00:00:00");
    detail.appendChild(el("p", "muted", when.toLocaleDateString(undefined, { weekday: "long", year: "numeric", month: "long", day: "numeric" })));
    if (ev.type === "announcement") {
      row(detail.appendChild(el("dl", "cal-dl")), "Audience", ev.center);
      if (ev.note) detail.appendChild(el("p", null, ev.note));
    } else {
      var dl = el("dl", "cal-dl");
      row(dl, "Course", ev.course);
      row(dl, "Batch", ev.batch_no);
      row(dl, "Training center", ev.center);
      row(dl, "Training dates", ev.dates);
      row(dl, "Schedule", ev.days + ", " + ev.time);
      row(dl, "Enrollment deadline", ev.deadline);
      row(dl, "Slots left", ev.slots_left + " of " + ev.slots);
      row(dl, "Status", ev.status_label);
      detail.appendChild(dl);
      if (ev.mine) detail.appendChild(el("p", "cal-note ok", "You are enrolled in this batch."));
      else if (ev.note) detail.appendChild(el("p", "cal-note", ev.note));
    }
    var actions = el("div", "actions");
    if (ev.url) actions.appendChild(link(ev.url, ev.type === "announcement" ? "Open announcement" : (ev.can_enroll ? "View course & enroll" : "View course")));
    if (ev.edit_url) actions.appendChild(link(ev.edit_url, "Edit", "btn btn-soft btn-sm"));
    if (actions.children.length) detail.appendChild(actions);
    open();
  }

  function showDay(key, list) {
    detail.textContent = "";
    var h = el("h3", null, new Date(key + "T00:00:00").toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" }));
    h.id = "cal-modal-title";
    detail.appendChild(h);
    var ul = el("div", "cal-day-list");
    list.forEach(function (ev) { ul.appendChild(chip(ev)); });
    detail.appendChild(ul);
    open();
  }

  root.querySelector("[data-cal-prev]").addEventListener("click", function () { view = new Date(view.getFullYear(), view.getMonth() - 1, 1); load(); });
  root.querySelector("[data-cal-next]").addEventListener("click", function () { view = new Date(view.getFullYear(), view.getMonth() + 1, 1); load(); });
  root.querySelector("[data-cal-today]").addEventListener("click", function () { var n = new Date(); view = new Date(n.getFullYear(), n.getMonth(), 1); load(); });
  root.querySelectorAll("[data-cal-filter]").forEach(function (f) { f.addEventListener("change", load); });
  root.querySelector("[data-cal-close]").addEventListener("click", close);
  modal.addEventListener("click", function (e) { if (e.target === modal) close(); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && !modal.hidden) close(); });
  // Opening a chip from the "+n more" list replaces the content; keep the modal open.
  load();
})();
