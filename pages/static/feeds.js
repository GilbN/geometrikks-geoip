function refreshStatus() {
  const now = Date.now();
  for (const row of document.querySelectorAll("article")) {
    const state = row.querySelector(".status");
    const due = now >= Date.parse(row.dataset.due);
    state.textContent = now >= Date.parse(row.dataset.late) ? "Overdue" : due ? "Due" : "Current";
    state.classList.toggle("waiting", due);
  }
}

refreshStatus();
setInterval(refreshStatus, 60000);

const announcement = document.querySelector(".announcement");
let announceTimer;
for (const button of document.querySelectorAll("button")) {
  button.hidden = false;
  const source = button.previousElementSibling;
  const label = button.textContent;
  let timer;
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(source.textContent);
      button.textContent = "Copied";
    } catch {
      const selection = window.getSelection();
      selection.selectAllChildren(source);
      button.textContent = document.execCommand("copy") ? "Copied" : "Selected";
    }
    clearTimeout(announceTimer);
    announcement.textContent = "";
    announceTimer = setTimeout(() => { announcement.textContent = button.textContent; }, 50);
    clearTimeout(timer);
    timer = setTimeout(() => { button.textContent = label; }, 2200);
  });
}
