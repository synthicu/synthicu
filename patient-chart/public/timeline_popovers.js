// One active source inspector. Pointer previews wait briefly; focus and pins do not.
export const HOVER_DELAY_MS = 120;

export function createPopoverController(render, {
  delay = HOVER_DELAY_MS, schedule = setTimeout, cancel = clearTimeout,
} = {}) {
  let active = null, mode = null, pending = null, timer = null;
  const clearPending = () => {
    if (timer !== null) cancel(timer);
    pending = null; timer = null;
  };
  const change = (next, nextMode = null) => {
    if (active === next && mode === nextMode) return;
    const previous = active;
    active = next; mode = nextMode;
    if (render({ previous, active, mode }) === false) {
      active = null; mode = null;
    }
  };
  return {
    get active() { return active; },
    get mode() { return mode; },
    hover(target) {
      clearPending();
      if (active === target) return;
      pending = target;
      timer = schedule(() => {
        pending = null; timer = null;
        change(target, 'hover');
      }, delay);
    },
    leave(target) {
      if (pending === target) clearPending();
      if (active === target && mode === 'hover') change(null);
    },
    focus(target) {
      clearPending();
      if (active !== target || mode === 'hover') change(target, 'focus');
    },
    blur(target) {
      if (active === target && mode !== 'pinned') change(null);
    },
    pin(target) {
      clearPending();
      change(active === target && mode === 'pinned' ? null : target,
        active === target && mode === 'pinned' ? null : 'pinned');
    },
    restore(target, pinned = false) {
      clearPending();
      change(target, pinned ? 'pinned' : 'focus');
    },
    dismiss() { clearPending(); change(null); },
  };
}

// Place inside one free rectangle beside the whole source cell. No panel-height
// read is needed: CSS caps/scrolls the contents within the available rectangle.
export function popoverPlacement(rect, viewport, { width = 400, height = 300, margin = 8, gap = 6 } = {}) {
  const { width: vw, height: vh } = viewport;
  // Controls remain actionable while a keyboard preview or a pin is open.
  const topEdge = Math.max(margin, (viewport.top || 0) + margin);
  if (rect.bottom <= 0 || rect.top >= vh || rect.right <= 0 || rect.left >= vw) return null;
  const availableWidth = Math.max(0, vw - 2 * margin);
  const availableHeight = Math.max(0, vh - margin - topEdge);
  if (availableWidth < 1 || availableHeight < 1) return null;
  const w = Math.min(width, availableWidth), h = Math.min(height, availableHeight);
  const clamp = (value, low, high) => Math.max(low, Math.min(value, high));
  const spaces = [
    { side: 'below', width: w, height: Math.min(h, vh - margin - Math.max(topEdge, rect.bottom + gap)) },
    { side: 'above', width: w, height: Math.min(h, Math.min(vh - margin, rect.top - gap) - topEdge) },
    { side: 'right', width: Math.min(w, vw - margin - Math.max(margin, rect.right + gap)), height: h },
    { side: 'left', width: Math.min(w, Math.min(vw - margin, rect.left - gap) - margin), height: h },
  ].filter(space => space.width >= 40 && space.height >= 40);
  const roomy = spaces.find(space => space.width >= Math.min(w, 240) && space.height >= Math.min(h, 160));
  const chosen = roomy || spaces.sort((a, b) => b.width * b.height - a.width * a.height)[0];
  if (!chosen) return null; // A cell fills the viewport: do not cover it.
  const result = { ...chosen, top: null, bottom: null, left: null, right: null };
  if (chosen.side === 'below' || chosen.side === 'above') {
    result.left = clamp(rect.left, margin, vw - margin - chosen.width);
    if (chosen.side === 'below') result.top = Math.max(topEdge, rect.bottom + gap);
    else result.bottom = Math.max(margin, vh - rect.top + gap);
  } else {
    result.top = clamp(rect.top, topEdge, vh - margin - chosen.height);
    if (chosen.side === 'right') result.left = Math.max(margin, rect.right + gap);
    else result.right = Math.max(margin, vw - rect.left + gap);
  }
  return result;
}

export function inspector(c, id, summary, content, label, classes = '', style = '') {
  // A button supports the same pin action with a pointer, keyboard or touch.
  return `<div id="${id}" class="tg-inspect ${classes}" ${style ? `style="${style}"` : ''}>
    <button class="tg-trigger" id="${id}-trigger" type="button" aria-expanded="false" aria-pressed="false" aria-controls="${id}-content">${summary}<span class="sr-only"> ${c.esc(label)} Click to pin; click again or press Escape to close.</span></button>
    <div id="${id}-content" class="tg-details" role="region" aria-label="${c.esc(label)}">${content}</div></div>`;
}
let resizeCleanup = () => {};
export function disposeInspectors() {
  const cleanup = resizeCleanup;
  resizeCleanup = () => {};
  cleanup();
}
export function bindInspectors(grid, root) {
  disposeInspectors();
  const view = grid.ownerDocument.defaultView, doc = grid.ownerDocument;
  const viewport = grid.querySelector('.tg-viewport');
  const marViewport = viewport?.classList.contains('tg-mar-context') ? grid.querySelector('.rx-viewport') : null;
  const controls = grid.querySelector('.tg-toolbar');
  const nodes = new WeakMap();
  const parts = details => {
    if (!nodes.has(details)) nodes.set(details, {
      trigger: details.querySelector('.tg-trigger'), panel: details.querySelector('.tg-details'),
      anchor: details.closest('.rx-point-cell, .tg-rate-cell, td') || details.querySelector('.tg-trigger'),
    });
    return nodes.get(details);
  };
  const geometry = details => popoverPlacement(parts(details).anchor.getBoundingClientRect(),
    { width: view.innerWidth, height: view.innerHeight,
      top: Math.max(0, controls?.getBoundingClientRect().bottom || 0) });
  const position = (details, placement) => {
    const panel = parts(details).panel;
    panel.style.width = `${placement.width}px`;
    panel.style.maxHeight = `${placement.height}px`;
    for (const edge of ['left', 'right', 'top', 'bottom']) {
      panel.style[edge] = placement[edge] === null ? 'auto' : `${placement[edge]}px`;
    }
    panel.dataset.side = placement.side;
  };
  const close = details => {
    details.removeAttribute('open'); details.removeAttribute('data-pinned');
    const { trigger } = parts(details);
    trigger.setAttribute('aria-expanded', 'false'); trigger.setAttribute('aria-pressed', 'false');
  };
  const controller = createPopoverController(({ previous, active, mode }) => {
    // Read source/control rectangles before any writes. Never measure hidden panel
    // contents or scan the grid on hover; fixed panels cannot resize source rows.
    const placement = active ? geometry(active) : null;
    if (previous && previous !== active) close(previous);
    if (!active) return;
    if (!placement) { close(active); return false; }
    position(active, placement);
    active.setAttribute('open', '');
    active.toggleAttribute('data-pinned', mode === 'pinned');
    const { trigger } = parts(active);
    trigger.setAttribute('aria-expanded', 'true');
    trigger.setAttribute('aria-pressed', String(mode === 'pinned'));
  });
  const find = target => {
    const details = target?.closest?.('.tg-inspect');
    return details && grid.contains(details) ? details : null;
  };
  const triggerAt = target => {
    const trigger = target?.closest?.('.tg-trigger');
    return trigger && grid.contains(trigger) ? trigger : null;
  };
  let restoringFocus = false;
  const over = event => {
    if (event.pointerType === 'touch') return;
    const trigger = triggerAt(event.target);
    if (trigger && !trigger.contains(event.relatedTarget)) controller.hover(find(trigger));
  };
  const out = event => {
    const trigger = triggerAt(event.target);
    if (trigger && !trigger.contains(event.relatedTarget)) controller.leave(find(trigger));
  };
  const focus = event => {
    if (restoringFocus) return;
    const details = find(event.target);
    if (details) controller.focus(details);
  };
  const blur = event => {
    const details = find(event.target);
    if (details && !details.contains(event.relatedTarget)) controller.blur(details);
  };
  const click = event => {
    const trigger = triggerAt(event.target);
    if (trigger) controller.pin(find(trigger));
  };
  const outside = event => {
    if (!controller.active?.contains(event.target)) controller.dismiss();
  };
  const dismiss = event => {
    if (event.key !== 'Escape' || root.querySelector('#record-dialog[open]')) return;
    if (!controller.active) { controller.dismiss(); return; }
    event.stopPropagation();
    const details = controller.active;
    if (details.contains(doc.activeElement)) {
      restoringFocus = true;
      parts(details).trigger.focus({ preventScroll: true });
      restoringFocus = false;
    }
    controller.dismiss();
  };
  const restore = event => {
    const details = find(event.target);
    if (details) controller.restore(details, event.detail?.pinned);
  };
  const reposition = event => {
    if (event?.target?.closest?.('.tg-details')) return;
    const details = controller.active;
    if (!details) return;
    const placement = geometry(details);
    if (placement) position(details, placement);
    else controller.dismiss();
  };
  const size = () => {
    if (!grid.isConnected) { disposeInspectors(); return; }
    if (viewport) {
      const remaining = view.innerHeight - viewport.getBoundingClientRect().top - 8;
      if (marViewport) {
        // Folded Vitals takes only its content height. Expanded context scrolls
        // within a bounded share, leaving the administration record in view.
        viewport.style.height = 'auto';
        viewport.style.maxHeight = `${Math.max(80, Math.min(240, remaining / 3))}px`;
        const marHeight = Math.max(80, view.innerHeight - marViewport.getBoundingClientRect().top - 8);
        marViewport.style.minHeight = `${Math.min(220, marHeight)}px`;
        marViewport.style.maxHeight = `${marHeight}px`;
      } else viewport.style.height = `${Math.max(220, remaining)}px`;
    }
    reposition();
  };
  const bindings = [
    [grid, 'pointerover', over], [grid, 'pointerout', out],
    [grid, 'focusin', focus], [grid, 'focusout', blur], [grid, 'click', click],
    [grid, 'tg-restore', restore], [view, 'pointerdown', outside], [view, 'click', outside],
    [view, 'keydown', dismiss], [view, 'resize', size], [view, 'scroll', reposition, true],
  ];
  for (const [element, event, handler, capture = false] of bindings) element.addEventListener(event, handler, capture);
  size();
  // History may contain several old disclosures; restore at most one inspector.
  const restored = grid.querySelector('.tg-inspect[open]');
  const wasPinned = restored?.hasAttribute('data-pinned');
  grid.querySelectorAll('.tg-inspect[open]').forEach(close);
  if (restored) controller.restore(restored, wasPinned);
  resizeCleanup = () => {
    controller.dismiss();
    for (const [element, event, handler, capture = false] of bindings) element.removeEventListener(event, handler, capture);
  };
  return resizeCleanup;
}
