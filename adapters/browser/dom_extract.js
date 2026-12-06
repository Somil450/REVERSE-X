() => {
  function cssPath(el) {
    if (el.getAttribute('data-testid')) {
      return `[data-testid="${CSS.escape(el.getAttribute('data-testid'))}"]`;
    }
    if (el.id) {
      return `#${CSS.escape(el.id)}`;
    }
    const parts = [];
    let cur = el;
    while (cur && cur.nodeType === 1 && cur.tagName.toLowerCase() !== 'html') {
      let part = cur.tagName.toLowerCase();
      if (cur.parentElement) {
        const siblings = Array.from(cur.parentElement.children).filter(
          (c) => c.tagName === cur.tagName
        );
        if (siblings.length > 1) {
          part += `:nth-of-type(${siblings.indexOf(cur) + 1})`;
        }
      }
      parts.unshift(part);
      cur = cur.parentElement;
    }
    return parts.join(' > ');
  }

  function isVisible(el) {
    const style = window.getComputedStyle(el);
    if (
      style.display === 'none' ||
      style.visibility === 'hidden' ||
      parseFloat(style.opacity) === 0
    ) {
      return false;
    }
    const rect = el.getBoundingClientRect();
    return rect.width > 0 || rect.height > 0;
  }

  function classifyKind(el) {
    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute('role') || '').toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (tag === 'dialog' || role === 'dialog') return 'dialog';
    if (role === 'switch') return 'switch';
    if (role === 'slider' || (tag === 'input' && type === 'range')) return 'slider';
    if (tag === 'select' || role === 'combobox' || role === 'listbox') return 'dropdown';
    if ((tag === 'input' && type === 'checkbox') || role === 'checkbox') return 'checkbox';
    if ((tag === 'input' && type === 'radio') || role === 'radio') return 'radio';
    if (tag === 'a' && el.hasAttribute('href')) return 'link';
    if (
      tag === 'button' ||
      role === 'button' ||
      (tag === 'input' && ['submit', 'button', 'reset'].includes(type))
    ) {
      return 'button';
    }
    if (tag === 'textarea' || tag === 'input') return 'text_input';
    if (tag === 'form') return 'form';
    return 'other';
  }

  const selectorQuery = [
    'a[href]',
    'button',
    'input',
    'select',
    'textarea',
    'dialog',
    '[role="button"]',
    '[role="switch"]',
    '[role="slider"]',
    '[role="combobox"]',
    '[role="checkbox"]',
    '[role="radio"]',
    '[role="dialog"]',
  ].join(',');

  const elements = Array.from(document.querySelectorAll(selectorQuery));
  const controls = elements.map((el, idx) => {
    const style = window.getComputedStyle(el);
    const kind = classifyKind(el);
    const tag = el.tagName.toLowerCase();
    const role = el.getAttribute('role') || '';
    const ariaLabel = el.getAttribute('aria-label') || '';
    const labelEl = el.id ? document.querySelector(`label[for="${CSS.escape(el.id)}"]`) : null;
    const text = (el.innerText || el.textContent || '').trim().slice(0, 120);
    const name = (
      ariaLabel ||
      (labelEl ? labelEl.innerText.trim() : '') ||
      el.getAttribute('name') ||
      text ||
      el.getAttribute('placeholder') ||
      ''
    ).slice(0, 120);
    const options = tag === 'select' ? Array.from(el.options).map((o) => o.value || o.text) : [];
    const form = el.closest('form');
    const fallbacks = [];
    if (el.getAttribute('name')) {
      fallbacks.push(`${tag}[name="${CSS.escape(el.getAttribute('name'))}"]`);
    }
    if (ariaLabel) fallbacks.push(`[aria-label="${CSS.escape(ariaLabel)}"]`);

    const attrs = {};
    const trackedAttrs = [
      'id',
      'name',
      'type',
      'role',
      'aria-checked',
      'aria-expanded',
      'aria-valuenow',
      'data-testid',
    ];
    for (const attr of el.attributes) {
      if (trackedAttrs.includes(attr.name)) {
        attrs[attr.name] = attr.value;
      }
    }

    let checked = null;
    if (kind === 'checkbox' || kind === 'radio') checked = Boolean(el.checked);
    if (kind === 'switch') {
      const ac = el.getAttribute('aria-checked');
      checked = ac !== null ? ac === 'true' : Boolean(el.checked);
    }

    return {
      control_id: `ctrl_${idx}_${tag}`,
      kind,
      tag,
      role,
      name,
      text,
      selector: cssPath(el),
      fallback_selectors: fallbacks,
      input_type: el.getAttribute('type'),
      value: el.value !== undefined && el.value !== null ? String(el.value).slice(0, 200) : null,
      placeholder: el.getAttribute('placeholder'),
      options,
      min_value: el.min !== '' && el.min !== undefined ? Number(el.min) : null,
      max_value: el.max !== '' && el.max !== undefined ? Number(el.max) : null,
      step_value:
        el.step !== '' && el.step !== undefined && el.step !== 'any' ? Number(el.step) : null,
      checked,
      disabled: Boolean(el.disabled || el.getAttribute('aria-disabled') === 'true'),
      visible: isVisible(el),
      href: el.getAttribute('href'),
      form_id: form ? form.id || cssPath(form) : null,
      computed_style: {
        display: style.display,
        color: style.color,
        backgroundColor: style.backgroundColor,
        fontFamily: style.fontFamily,
      },
      attributes: attrs,
    };
  });

  const forms = Array.from(document.querySelectorAll('form')).map((form, idx) => {
    const fId = form.id || cssPath(form) || `form_${idx}`;
    const fields = controls
      .filter((c) => c.form_id === fId && c.kind !== 'button')
      .map((c) => c.control_id);
    const submits = controls
      .filter((c) => c.form_id === fId && c.kind === 'button')
      .map((c) => c.control_id);
    return {
      form_id: fId,
      action: form.getAttribute('action') || '',
      method: (form.getAttribute('method') || 'GET').toUpperCase(),
      selector: cssPath(form),
      field_ids: fields,
      submit_control_ids: submits,
    };
  });

  const dialogsOpen = Array.from(document.querySelectorAll('dialog[open], [role="dialog"]'))
    .filter(isVisible)
    .map((d) => (d.getAttribute('aria-label') || d.id || 'dialog').slice(0, 80));

  const scripts = Array.from(document.querySelectorAll('script[src]')).map(
    (s) => s.getAttribute('src') || ''
  );
  const stylesheets = Array.from(document.querySelectorAll('link[rel="stylesheet"]')).map(
    (l) => l.getAttribute('href') || ''
  );

  function maxDepth(node, depth) {
    if (!node || !node.children || node.children.length === 0) return depth;
    let m = depth;
    for (const c of node.children) {
      if (depth < 40) m = Math.max(m, maxDepth(c, depth + 1));
    }
    return m;
  }

  const allNodes = document.querySelectorAll('*');
  const twHits = Array.from(allNodes)
    .slice(0, 120)
    .reduce((acc, el) => {
      const cls = typeof el.className === 'string' ? el.className : '';
      return acc + (/\b(flex|grid|px-\d|py-\d|bg-\w+-\d+|text-\w+-\d+|rounded)\b/.test(cls) ? 1 : 0);
    }, 0);

  const rootEl = document.getElementById('root');
  const hasReactRoot = Boolean(
    document.querySelector('[data-reactroot]') ||
      Object.keys(rootEl || {}).some((k) => k.startsWith('__react'))
  );
  const hasVueApp = Array.from(allNodes)
    .slice(0, 40)
    .some((el) => Boolean(el.__vue_app__ || el.__vue__));

  const localKeys = [];
  for (let i = 0; i < window.localStorage.length; i++) {
    const k = window.localStorage.key(i);
    const v = window.localStorage.getItem(k) || '';
    localKeys.push({ key: k, length: v.length });
  }
  const sessionKeys = [];
  for (let i = 0; i < window.sessionStorage.length; i++) {
    const k = window.sessionStorage.key(i);
    const v = window.sessionStorage.getItem(k) || '';
    sessionKeys.push({ key: k, length: v.length });
  }

  return {
    title: document.title || '',
    html_snippet: document.documentElement.outerHTML.slice(0, 4000),
    dom_depth: maxDepth(document.body, 1),
    dom_node_count: allNodes.length,
    text_excerpt: (document.body ? document.body.innerText : '').slice(0, 600),
    controls,
    forms,
    dialogs_open: dialogsOpen,
    scripts,
    stylesheets,
    runtime_markers: {
      has_react_root: hasReactRoot,
      has_react_devtools: Boolean(window.__REACT_DEVTOOLS_GLOBAL_HOOK__),
      has_next_data: Boolean(window.__NEXT_DATA__),
      has_vue_app: hasVueApp,
      has_ng_version: Boolean(document.querySelector('[ng-version]')),
      tailwind_utility_hits: twHits,
    },
    local_keys: localKeys,
    session_keys: sessionKeys,
  };
}
