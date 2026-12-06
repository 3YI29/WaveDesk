"use strict";

(() => {
  const pill = document.getElementById("release-update");
  const dialog = document.getElementById("update-dialog");
  const install = document.getElementById("update-install");
  const message = document.getElementById("update-status");
  let restarting = false;

  async function read() {
    try {
      const response = await fetch("/api/update", {cache: "no-store"});
      if (!response.ok) return;
      const update = await response.json();
      if (update.tag) {
        pill.textContent = "有新版 " + update.tag;
        pill.hidden = false;
        document.getElementById("update-title").textContent = "WaveDesk " + update.tag;
        document.getElementById("update-download").href = update.url;
        const active = ["downloading", "restarting"].includes(update.stage);
        restarting = update.stage === "restarting";
        install.disabled = active || !update.automatic;
        message.textContent = restarting ? "正在替换程序并重新打开 WaveDesk…"
          : active ? "正在下载并核验安装包…"
          : update.stage === "failed" ? "更新未完成。可以重试，或手动打开下载页。"
          : !update.automatic ? "当前安装方式可通过下载页手动更新。" : "";
      }
      if (["checking", "downloading", "restarting"].includes(update.stage)) setTimeout(read, 600);
    } catch (_) {
      if (restarting) message.textContent = "请稍等，新版 WaveDesk 会在浏览器中打开。";
    }
  }

  pill.addEventListener("click", () => dialog.showModal());
  install.addEventListener("click", async () => {
    install.disabled = true;
    try {
      const response = await fetch("/api/update", {method: "POST"});
      if (!response.ok) throw Error();
      void read();
    } catch (_) {
      install.disabled = false;
      message.textContent = "暂时无法启动更新。可以重试，或手动打开下载页。";
    }
  });
  void read();
})();
