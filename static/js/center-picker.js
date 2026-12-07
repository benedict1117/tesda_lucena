/* Admin form: click the map (or drag the pin) to fill in a training center's latitude and longitude. */
(function () {
  "use strict";
  var box = document.getElementById("pick-map");
  var lat = document.getElementById("id_latitude");
  var lng = document.getElementById("id_longitude");
  if (!box || !lat || !lng || !window.L) return;

  var start = [parseFloat(lat.value), parseFloat(lng.value)];
  var has = !isNaN(start[0]) && !isNaN(start[1]);
  var map = L.map(box).setView(has ? start : [13.9372, 121.617], has ? 16 : 13);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  }).addTo(map);

  var marker = null;
  function place(latlng, move) {
    if (marker) marker.setLatLng(latlng);
    else {
      marker = L.marker(latlng, { draggable: true }).addTo(map);
      marker.on("dragend", function () { fill(marker.getLatLng()); });
    }
    if (move) map.setView(latlng, Math.max(map.getZoom(), 16));
  }
  function fill(ll) {
    lat.value = ll.lat.toFixed(6);
    lng.value = ll.lng.toFixed(6);
  }
  if (has) place(start, false);
  map.on("click", function (e) { place(e.latlng, false); fill(e.latlng); });
  [lat, lng].forEach(function (input) {
    input.addEventListener("change", function () {
      var a = parseFloat(lat.value), b = parseFloat(lng.value);
      if (!isNaN(a) && !isNaN(b)) place([a, b], true);
    });
  });
  setTimeout(function () { map.invalidateSize(); }, 200);
})();
