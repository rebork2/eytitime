/* Клиентская логика «ЭйТи Тайм»: подсчёт итогов табеля, добавление строк, подтверждения. */
(function () {
  "use strict";

  function parseHours(text) {
    text = (text || "").trim().replace(",", ".");
    if (!text) return 0;
    if (text.indexOf(":") >= 0) {
      var p = text.split(":");
      return (parseInt(p[0], 10) || 0) + (parseInt(p[1], 10) || 0) / 60;
    }
    var v = parseFloat(text);
    return isNaN(v) ? NaN : v;
  }

  function fmt(v) {
    return (Math.round(v * 10) / 10).toString().replace(".", ",");
  }

  /* Пересчёт итогов по строкам и по дням; подсветка ошибок и переработок */
  function recalc(table) {
    var dayTotals = {};
    table.querySelectorAll("tr[data-row]").forEach(function (row) {
      var sum = 0;
      row.querySelectorAll("input.h").forEach(function (inp) {
        var v = parseHours(inp.value);
        inp.classList.toggle("invalid", isNaN(v) || v < 0 || v > (parseFloat(inp.dataset.max) || 24));
        if (!isNaN(v)) {
          sum += v;
          var d = inp.dataset.day;
          if (d) dayTotals[d] = (dayTotals[d] || 0) + v;
        }
      });
      var cell = row.querySelector(".row-total");
      if (cell) cell.textContent = fmt(sum);
    });
    var week = 0;
    table.querySelectorAll(".day-total").forEach(function (th) {
      var v = dayTotals[th.dataset.day] || 0;
      var norm = parseFloat(th.dataset.norm) || 0;
      week += v;
      th.textContent = fmt(v);
      th.classList.toggle("over", v > norm + 4 || v > 24);
      th.classList.toggle("under", norm > 0 && v > 0 && v < norm);
      th.classList.toggle("exact", norm > 0 && Math.abs(v - norm) < 0.01);
    });
    var wt = table.querySelector("#week-total");
    if (wt) wt.textContent = fmt(week);
  }

  document.querySelectorAll("table.ts").forEach(function (table) {
    table.addEventListener("input", function () { recalc(table); });
    recalc(table);
  });

  /* Проверка табеля до сохранения: те же правила сервера, вызов REST API без перезагрузки страницы */
  var check = document.getElementById("ts-check");
  if (check && window.fetch) {
    var timer = null, lastRequest = 0;
    var showCheck = function (result) {
      check.textContent = "";
      [["errors", "error"], ["warnings", "warn"]].forEach(function (kind) {
        (result[kind[0]] || []).forEach(function (text) {
          var el = document.createElement("div");
          el.className = "flash " + kind[1];
          el.textContent = text;
          check.appendChild(el);
        });
      });
    };
    var runCheck = function () {
      var cells = [], bad = false, number = ++lastRequest;
      document.querySelectorAll("#ts-table input.h").forEach(function (inp) {
        var m = /^h_(\d+)_(\d+)_(.+)$/.exec(inp.name), v = parseHours(inp.value);
        if (isNaN(v)) { bad = true; return; }
        if (m && v !== 0) cells.push({ project_id: +m[1], work_type_id: +m[2], date: m[3], hours: v });
      });
      if (bad) { showCheck({}); return; }      // нечисловая ячейка уже подсвечена
      fetch(check.dataset.url, {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": window.CSRF },
        body: JSON.stringify({ week: check.dataset.week, cells: cells })
      }).then(function (r) { return r.ok ? r.json() : {}; })
        .then(function (result) { if (number === lastRequest) showCheck(result); })
        .catch(function () { /* нет связи: проверка всё равно выполнится при сохранении */ });
    };
    document.getElementById("ts-table").addEventListener("input", function () {
      clearTimeout(timer);
      timer = setTimeout(runCheck, 500);
    });
  }

  /* Добавление строки «проект × вид работ» в табель */
  var addBtn = document.getElementById("add-row-btn");
  if (addBtn) {
    addBtn.addEventListener("click", function () {
      var ps = document.getElementById("new-project");
      var ws = document.getElementById("new-wt");
      if (!ps.value) { ps.focus(); return; }
      var exists = document.querySelector('input[name^="h_' + ps.value + "_" + ws.value + '_"]');
      if (exists) { exists.focus(); return; }
      var tpl = document.getElementById("row-tpl").content.cloneNode(true);
      tpl.querySelector("[data-project]").textContent = ps.options[ps.selectedIndex].text;
      tpl.querySelector("[data-wt]").textContent = ws.options[ws.selectedIndex].text;
      tpl.querySelectorAll("input.h").forEach(function (inp) {
        inp.name = "h_" + ps.value + "_" + ws.value + "_" + inp.dataset.name;
      });
      tpl.querySelector("[data-comment]").name = "c_" + ps.value + "_" + ws.value;
      var tbody = document.querySelector("#ts-table tbody");
      tbody.appendChild(tpl);
      var first = tbody.lastElementChild.querySelector("input.h:not([readonly])");
      if (first) first.focus();
      ps.value = "";
    });
  }

  /* Выбрать/снять все записи при согласовании */
  document.querySelectorAll("[data-check-all]").forEach(function (box) {
    box.addEventListener("change", function () {
      box.closest("table").querySelectorAll('input[name="entry"]').forEach(function (c) { c.checked = box.checked; });
    });
  });

  /* Подтверждение удаления */
  document.querySelectorAll("form[data-confirm]").forEach(function (f) {
    f.addEventListener("submit", function (e) {
      if (!window.confirm(f.dataset.confirm)) e.preventDefault();
    });
  });

  /* Скрываем уведомления через 8 секунд */
  setTimeout(function () {
    document.querySelectorAll(".flash.ok").forEach(function (el) { el.classList.add("fade"); });
  }, 8000);
})();
