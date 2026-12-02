// Печать готового HTML-документа без всплывающих окон: скрытый iframe + srcdoc.
// window.open в оболочке блокируется (репорт 01.12: «разрешите всплывающие окна»),
// печать из iframe работает и в Electron, и в браузере.
export function printDocument(html) {
  const fr = document.createElement("iframe");
  fr.setAttribute("aria-hidden", "true");
  fr.style.cssText = "position:fixed;right:0;bottom:0;width:0;height:0;border:0;visibility:hidden";
  fr.srcdoc = html;
  fr.onload = () => {
    try { fr.contentWindow.focus(); fr.contentWindow.print(); }
    catch { /* печать недоступна — фрейм молча уберётся таймером */ }
    // Снять фрейм сразу — значит отменить печать на медленных драйверах; минуты достаточно.
    setTimeout(() => fr.remove(), 120000);
  };
  document.body.appendChild(fr);
  return fr;
}
