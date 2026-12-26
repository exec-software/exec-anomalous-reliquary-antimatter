/** Folder selection for the standalone loopback preview. The desktop uses its system chooser. */
export function chooseFolderPath(cancelOnUnload: () => void, projectParent = false): Promise<string | null> {
  return new Promise((resolve) => {
    const previousFocus = document.activeElement;
    const dialog = document.createElement('dialog');
    dialog.className = 'w-[min(28rem,calc(100vw-2rem))] rounded-xl border border-line bg-surface-2 p-5 text-ink shadow-2xl backdrop:bg-black/60';
    dialog.setAttribute('aria-labelledby', 'folder-path-title');
    dialog.innerHTML = `
      <form class="space-y-4">
        <h2 id="folder-path-title" class="text-sm font-semibold">${projectParent ? 'Choose parent folder for the new NIL Framework project' : 'Choose working directory'}</h2>
        <label class="block text-xs text-ink-2">Absolute folder path
          <input name="path" required autofocus autocomplete="off" spellcheck="false"
            class="mt-1 w-full rounded-md border border-line bg-surface-3 px-3 py-2 text-sm text-ink focus:border-primary focus:outline-none">
        </label>
        <div class="flex justify-end gap-2">
          <button type="button" class="rounded-md border border-line px-3 py-2 text-xs text-ink hover:bg-surface-3">Cancel</button>
          <button type="submit" class="rounded-md bg-primary px-3 py-2 text-xs text-on-primary">${projectParent ? 'Choose folder' : 'Open'}</button>
        </div>
      </form>`;
    const form = dialog.querySelector('form')!;
    const input = form.querySelector('input')!;
    const finish = (path: string | null) => {
      window.removeEventListener('pagehide', cancelOnUnload);
      dialog.close();
      dialog.remove();
      if (previousFocus instanceof HTMLElement && previousFocus.isConnected) previousFocus.focus();
      resolve(path);
    };
    form.addEventListener('submit', (event) => { event.preventDefault(); finish(input.value); });
    form.querySelector('button[type=button]')!.addEventListener('click', () => finish(null));
    dialog.addEventListener('cancel', (event) => { event.preventDefault(); finish(null); });
    window.addEventListener('pagehide', cancelOnUnload, { once: true });
    document.body.append(dialog);
    dialog.showModal();
  });
}
