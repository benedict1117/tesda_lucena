/* TESDA centers map (Leaflet + OpenStreetMap). Used by the centers page and a center's detail page. */
(function () {
  "use strict";
  var el = document.getElementById("centers-map");
  var dataEl = document.getElementById("centers-data");
  if (!el || !dataEl || !window.L) return;

  var centers = JSON.parse(dataEl.textContent || "[]");
  var map = L.map(el, { scrollWheelZoom: false }).setView([13.9372, 121.617], 12);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    referrerPolicy: 'strict-origin-when-cross-origin',
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  }).addTo(map);
  map.once("focus", function () { map.scrollWheelZoom.enable(); }); // scroll the page first, zoom after a click

  function line(icon, text) {
    var p = document.createElement("p");
    p.className = "pop-line";
    var i = document.createElement("i");
    i.className = "bi " + icon;
    p.append(i, " " + text);
    return p;
  }

  // Popup content is built with DOM nodes (textContent), never innerHTML, so center data cannot inject markup.
  function popup(c) {
    var box = document.createElement("div");
    box.className = "map-pop";
    if (c.image) {
      var img = document.createElement("img");
      img.src = c.image;
      img.alt = "";
      box.append(img);
    }
    var h = document.createElement("strong");
    h.textContent = c.name;
    box.append(h, line("bi-geo-alt", c.address));
    if (c.contact) box.append(line("bi-telephone", c.contact));
    if (c.courses && c.courses.length) box.append(line("bi-book", c.courses.join(", ")));
    var links = document.createElement("div");
    links.className = "pop-links";
    var more = document.createElement("a");
    more.href = c.url;
    more.textContent = "View details";
    links.append(more);
    if (c.website) {
      var site = document.createElement("a");
      site.href = c.website;
      site.target = "_blank";
      site.rel = "noopener noreferrer";
      site.textContent = "Website";
      links.append(site);
    }
    box.append(links);
    return box;
  }

  var markers = {};
  var points = [];
  centers.forEach(function (c) {
    if (c.lat === null || c.lng === null) return;
    var m = L.marker([c.lat, c.lng]).addTo(map).bindPopup(popup(c), { maxWidth: 260 });
    m.on("click", function () { highlight(c.id); });
    markers[c.id] = m;
    points.push([c.lat, c.lng]);
  });
  if (points.length > 1) map.fitBounds(points, { padding: [40, 40] });
  else if (points.length === 1) map.setView(points[0], 15);
  setTimeout(function () { map.invalidateSize(); }, 200);

  function highlight(id) {
    document.querySelectorAll("[data-center-card]").forEach(function (card) {
      var on = card.dataset.centerCard === String(id);
      card.classList.toggle("is-active", on);
      if (on) card.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
  }

  // "Show on map" buttons in the list
  document.querySelectorAll("[data-focus-center]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var m = markers[btn.dataset.focusCenter];
      if (!m) return;
      el.scrollIntoView({ behavior: "smooth", block: "center" });
      map.flyTo(m.getLatLng(), 16);
      m.openPopup();
      highlight(btn.dataset.focusCenter);
    });
  });

  // live search over the center cards
  var search = document.getElementById("center-search");
  if (search) {
    search.addEventListener("input", function () {
      var term = search.value.trim().toLowerCase();
      var shown = 0;
      document.querySelectorAll("[data-center-card]").forEach(function (card) {
        var hit = !term || card.textContent.toLowerCase().indexOf(term) !== -1;
        card.hidden = !hit;
        if (hit) shown += 1;
        var m = markers[card.dataset.centerCard];
        if (m) { if (hit) m.addTo(map); else map.removeLayer(m); }
      });
      var none = document.getElementById("center-none");
      if (none) none.hidden = shown !== 0;
    });
  }
})();
