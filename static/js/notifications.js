/* Notifications: tick a box to mark read/unread without reloading the page. Falls back to normal form posts. */
(function () {
  "use strict";

  function csrf(form) {
    var input = form.querySelector("input[name=csrfmiddlewaretoken]");
    return input ? input.value : "";
  }

  function toast(text) {
    var t = document.createElement("div");
    t.className = "toast";
    t.setAttribute("role", "alert");
    t.textContent = text;
    document.body.appendChild(t);
    requestAnimationFrame(function () { t.classList.add("show"); });
    setTimeout(function () { t.classList.remove("show"); setTimeout(function () { t.remove(); }, 300); }, 3500);
  }

  function setCount(n) {
    var bell = document.querySelector(".bell");
    if (bell) {
      var badge = bell.querySelector(".count");
      if (n > 0) {
        if (!badge) {
          badge = document.createElement("span");
          badge.className = "count";
          badge.setAttribute("data-unread-count", "");
          bell.appendChild(badge);
        }
        badge.textContent = n;
      } else if (badge) {
        badge.remove();
      }
    }
    document.querySelectorAll("[data-unread-label]").forEach(function (el) { el.textContent = n + " unread"; });
    document.querySelectorAll("[data-mark-all]").forEach(function (f) { f.hidden = n === 0; });
  }

  function post(form, extra) {
    var data = new FormData(form);
    Object.keys(extra || {}).forEach(function (k) { data.set(k, extra[k]); });
    return fetch(form.action, {
      method: "POST",
      body: data,
      headers: { "X-Requested-With": "XMLHttpRequest", "Accept": "application/json", "X-CSRFToken": csrf(form) },
      credentials: "same-origin",
    }).then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    });
  }

  document.addEventListener("change", function (e) {
    var box = e.target;
    var form = box.closest && box.closest("[data-notif-toggle]");
    if (!form || box.type !== "checkbox") return;
    var item = form.closest("[data-notif]");
    var wanted = box.checked;
    box.disabled = true;
    post(form, { read: wanted ? "1" : "0" })
      .then(function (res) {
        if (item) item.classList.toggle("unread", !res.is_read);
        setCount(res.unread_count);
      })
      .catch(function () {
        box.checked = !wanted;
        toast("Could not update the notification. Please try again.");
      })
      .then(function () { box.disabled = false; });
  });

  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form.matches || !form.matches("[data-mark-all]")) return;
    e.preventDefault();
    post(form)
      .then(function (res) {
        document.querySelectorAll("[data-notif].unread").forEach(function (n) {
          n.classList.remove("unread");
          var c = n.querySelector("input[type=checkbox]");
          if (c) c.checked = true;
        });
        setCount(res.unread_count);
      })
      .catch(function () { form.submit(); });
  });
})();
