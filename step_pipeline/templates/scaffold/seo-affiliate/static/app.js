// Клик по партнёрской ссылке: цель Метрики, если счётчик подключён на странице.
// Без window.ym или window.METRIKA_ID обработчик ничего не делает и переход не отменяет.
(function () {
  "use strict";
  document.addEventListener("click", function (event) {
    var target = event.target;
    var link = target && target.closest ? target.closest("a[data-partner]") : null;
    if (!link) {
      return;
    }
    var id = link.getAttribute("data-partner");
    if (typeof window.ym === "function" && window.METRIKA_ID) {
      window.ym(window.METRIKA_ID, "reachGoal", "partner_click", { 'partner': id });
    }
  });
})();
