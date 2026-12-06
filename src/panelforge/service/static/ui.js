(() => {
  const topbar = document.querySelector(".topbar");
  const toggle = document.querySelector(".nav-toggle");
  if (topbar && toggle) {
    toggle.addEventListener("click", () => {
      const open = topbar.classList.toggle("nav-open");
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
    });
  }

  const dialog = document.getElementById("confirm-dialog");
  const message = document.getElementById("confirm-message");
  let pendingForm = null;
  let pendingButton = null;

  function ask(text, form, button) {
    if (!dialog || !message) {
      return window.confirm(text);
    }
    pendingForm = form || null;
    pendingButton = button || null;
    message.textContent = text;
    dialog.showModal();
    return false;
  }

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    const text = form.dataset.confirm;
    if (!text || form.dataset.confirmed === "1") return;
    event.preventDefault();
    ask(text, form, null);
  }, true);

  document.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-confirm]");
    if (!button) return;
    if (button.dataset.confirmed === "1") return;
    event.preventDefault();
    event.stopImmediatePropagation();
    ask(button.dataset.confirm, null, button);
  }, true);

  document.querySelectorAll("tr[data-href]").forEach((row) => {
    const go = () => { window.location.href = row.dataset.href; };
    row.addEventListener("click", (event) => {
      if (event.target.closest("a, button, input, select, textarea")) return;
      go();
    });
    row.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.target.closest("a, button, input, select, textarea")) {
        event.preventDefault();
        go();
      }
    });
  });

  const bulk = document.getElementById("series-bulk");
  const selectionCount = document.querySelector("[data-selection-count]");
  if (bulk && selectionCount) {
    const boxes = () => [...bulk.ownerDocument.querySelectorAll('input[name="logical_id"][form="series-bulk"]')];
    const scope = () => bulk.querySelector('input[name="scope"]:checked')?.value || "page";
    const update = () => {
      const checked = boxes().filter((box) => box.checked).length;
      const current = scope();
      const action = bulk.querySelector('select[name="bulk_action"]')?.value || "queue";
      const allEligible = action === "download" ? bulk.dataset.downloadable
        : action === "reexport" ? bulk.dataset.reexportable : bulk.dataset.queueable;
      const filteredEligible = action === "download" ? bulk.dataset.filteredDownloadable
        : action === "reexport" ? bulk.dataset.filteredReexportable : bulk.dataset.filteredQueueable;
      selectionCount.textContent = current === "page"
        ? `${checked} selected on this page`
        : current === "filtered"
          ? `All filtered results (${bulk.dataset.filtered}; ${filteredEligible} eligible for this action)`
          : `All eligible in series (${allEligible} for this action)`;
      document.querySelectorAll("[data-action-count]").forEach((el) => {
        const key = el.dataset.actionCount;
        if (current === "page") {
          el.textContent = String(boxes().filter((box) => box.checked
            && box.dataset[key] === "1").length);
        } else if (current === "filtered") {
          el.textContent = el.dataset.filtered || "0";
        } else {
          el.textContent = el.dataset.all || "0";
        }
      });
    };
    bulk.addEventListener("change", update);
    boxes().forEach((box) => box.addEventListener("change", update));
    update();
  }

  if (!dialog) return;
  dialog.addEventListener("close", () => {
    const confirmed = dialog.returnValue === "confirm";
    const form = pendingForm;
    const button = pendingButton;
    pendingForm = null;
    pendingButton = null;
    dialog.returnValue = "";
    if (!confirmed) return;
    if (form) {
      form.dataset.confirmed = "1";
      form.requestSubmit();
    } else if (button) {
      button.dataset.confirmed = "1";
      button.click();
    }
  });
})();
