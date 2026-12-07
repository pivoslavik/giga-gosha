import RFB from "/novnc/core/rfb.js";

const status = document.querySelector("#status");
const screen = document.querySelector("#screen");

const token = location.hash.slice(1);
history.replaceState(null, "", "/");

if (!token) {
  status.textContent = "Откройте ссылку с токеном доступа";
} else {
  const url = new URL("/ws", location.href);
  url.protocol = location.protocol === "https:" ? "wss:" : "ws:";

  const rfb = new RFB(screen, url.href, {
    wsProtocols: ["binary", token],
  });

  rfb.scaleViewport = true;
  rfb.resizeSession = false;
  rfb.focusOnClick = true;

  rfb.addEventListener("connect", () => {
    status.textContent = "Браузер подключён";
  });

  rfb.addEventListener("disconnect", () => {
    status.textContent = "Соединение закрыто";
  });

  window.addEventListener("pagehide", () => {
    rfb.disconnect();
  });
}
