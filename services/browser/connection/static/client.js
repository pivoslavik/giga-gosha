import RFB from "/novnc/core/rfb.js";

const status = document.querySelector("#status");
const screen = document.querySelector("#screen");
const save = document.querySelector("#save");
const end = document.querySelector("#end");
const remove = document.querySelector("#delete");
const buttons = [save, end, remove];

const token = location.hash.slice(1);
history.replaceState(null, "", "/");

let rfb;
let connected = false;
let busy = false;
let finished = false;
let canSave = false;

function disableButtons(disabled) {
  for (const button of buttons) {
    button.disabled = disabled;
  }
  if (!disabled) save.disabled = !canSave;
}

async function command(path, successMessage) {
  if (busy || finished) return;
  busy = true;
  disableButtons(true);
  rfb.viewOnly = true;

  try {
    const response = await fetch(path, {
      method: "POST",
      headers: {Authorization: `Bearer ${token}`},
    });
    let result;
    try {
      result = await response.json();
    } catch {
      result = {error: `Ошибка доступа (${response.status})`};
    }
    if (!response.ok) throw new Error(result.error);

    finished = true;
    rfb.disconnect();
    status.textContent = successMessage;
  } catch (error) {
    status.textContent = error instanceof TypeError
      ? "Не удалось получить ответ. Проверьте состояние сессии."
      : error.message;
    rfb.viewOnly = false;
    disableButtons(!connected);
  } finally {
    busy = false;
  }
}

if (!token) {
  status.textContent = "Откройте ссылку с токеном доступа";
} else {
  const url = new URL("/ws", location.href);
  url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
  rfb = new RFB(screen, url.href, {wsProtocols: ["binary", token]});
  rfb.scaleViewport = true;
  rfb.resizeSession = false;
  rfb.focusOnClick = true;

  rfb.addEventListener("connect", async () => {
    connected = true;
    try {
      const response = await fetch("/api/status", {headers: {Authorization: `Bearer ${token}`}});
      if (!response.ok) throw new Error("Не удалось получить состояние сессии");
      const state = await response.json();
      canSave = state.can_save;
      status.textContent = canSave ? "Браузер подключён" : "Сессия браузера уже завершена.";
      disableButtons(busy || finished);
    } catch (error) {
      status.textContent = error.message;
    }
  });
  rfb.addEventListener("disconnect", () => {
    connected = false;
    disableButtons(true);
    if (!busy && !finished) status.textContent = "Соединение закрыто";
  });
  window.addEventListener("pagehide", () => rfb.disconnect());
}

save.onclick = () => command("/api/save", "Сессия браузера сохранена и закрыта");
end.onclick = () => command("/api/end", "Сессия завершена без сохранения");
remove.onclick = () => command("/api/delete", "Сохранённая авторизация удалена");
