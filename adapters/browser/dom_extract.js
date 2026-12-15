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
    const toggle = (
      el.getAttribute('data-bs-toggle') ||
      el.getAttribute('data-toggle') ||
      ''
    ).toLowerCase();
    if (tag === 'dialog' || role === 'dialog') return 'dialog';
    if (role === 'tab' || toggle === 'tab') return 'tab';
    if (role === 'menuitem') return 'menu_item';
    if (role === 'switch') return 'switch';
    if (role === 'slider' || (tag === 'input' && type === 'range')) return 'slider';
    if (tag === 'input' && (type === 'checkbox' || role === 'checkbox')) return 'checkbox';
    if (tag === 'input' && (type === 'radio' || role === 'radio')) return 'radio';
    if (tag === 'input' && ['submit', 'button', 'reset'].includes(type)) return 'button';
    if (
      tag === 'input' &&
      (type === 'search' ||
        role === 'searchbox' ||
        /search|query|^q$/i.test(
          `${el.getAttribute('name') || ''} ${el.getAttribute('placeholder') || ''} ${el.getAttribute('aria-label') || ''}`
        ))
    ) {
      return 'search';
    }
    if (tag === 'textarea' || tag === 'input') return 'text_input';
    if (tag === 'select' || role === 'combobox' || role === 'listbox') return 'dropdown';
    if (role === 'checkbox') return 'checkbox';
    if (role === 'radio') return 'radio';
    if (role === 'searchbox') return 'search';
    if (tag === 'a' && el.hasAttribute('href')) return 'link';
    if (tag === 'button' || role === 'button') return 'button';
    if (tag === 'form') return 'form';
    return 'other';
  }

  function detectZone(el) {
    if (el.closest('dialog, [role="dialog"]')) return 'dialog';
    if (el.closest('nav, [role="navigation"]')) return 'nav';
    if (el.closest('footer, [role="contentinfo"]')) return 'footer';
    const rel = (el.getAttribute('rel') || '').toLowerCase();
    const aria = (el.getAttribute('aria-label') || '').toLowerCase();
    if (rel === 'next' || rel === 'prev' || /\b(next|previous|page)\b/.test(aria)) {
      return 'pagination';
    }
    return 'main';
  }

  const selectorQuery = [
    'a[href]',
    'button',
    'input',
    'select',
    'textarea',
    'dialog',
    '[role="button"]',
    '[role="tab"]',
    '[role="menuitem"]',
    '[role="switch"]',
    '[role="slider"]',
    '[role="searchbox"]',
    '[role="combobox"]',
    '[role="listbox"]',
    '[role="checkbox"]',
    '[role="radio"]',
    '[role="dialog"]',
    '[data-toggle="tab"]',
    '[data-bs-toggle="tab"]',
  ].join(',');

  const elements = Array.from(document.querySelectorAll(selectorQuery));
  const controls = elements.map((el, idx) => {
    let style = { display: '', color: '', backgroundColor: '', fontFamily: '' };
    try {
      style = window.getComputedStyle(el) || style;
    } catch (_) {}
    const kind = classifyKind(el);
    const tag = el.tagName.toLowerCase();
    const role = el.getAttribute('role') || '';
    const ariaLabel = el.getAttribute('aria-label') || '';
    const labelEl = el.id ? document.querySelector(`label[for="${CSS.escape(el.id)}"]`) : null;
    let rawText = '';
    try {
      rawText = el.innerText || el.textContent || '';
    } catch (_) {
      rawText = el.textContent || '';
    }
    const text = rawText.trim().slice(0, 120);
    let labelText = '';
    try {
      labelText = labelEl ? (labelEl.innerText || labelEl.textContent || '').trim() : '';
    } catch (_) {
      labelText = '';
    }
    const name = (
      ariaLabel ||
      labelText ||
      el.getAttribute('name') ||
      text ||
      el.getAttribute('placeholder') ||
      ''
    ).slice(0, 120);
    const options =
      tag === 'select' && el.options
        ? Array.from(el.options).map((o) => o.value || o.text)
        : [];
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
    attrs.zone = detectZone(el);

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
  let hasReactRoot = false;
  try {
    hasReactRoot = Boolean(
      document.querySelector('[data-reactroot]') ||
        Object.keys(rootEl || {}).some((k) => k.startsWith('__react'))
    );
  } catch (_) {}
  const hasVueApp = Array.from(allNodes)
    .slice(0, 40)
    .some((el) => {
      try {
        return Boolean(el.__vue_app__ || el.__vue__);
      } catch (_) {
        return false;
      }
    });

  const localKeys = [];
  try {
    const ls = window.localStorage;
    for (let i = 0; i < ls.length; i++) {
      const k = ls.key(i);
      if (k !== null) {
        const v = ls.getItem(k) || '';
        localKeys.push({ key: k, length: v.length });
      }
    }
  } catch (_) {
    // Restricted storage contexts (sandboxed/consent/error documents) raise SecurityError.
  }

  const sessionKeys = [];
  try {
    const ss = window.sessionStorage;
    for (let i = 0; i < ss.length; i++) {
      const k = ss.key(i);
      if (k !== null) {
        const v = ss.getItem(k) || '';
        sessionKeys.push({ key: k, length: v.length });
      }
    }
  } catch (_) {
    // Restricted storage contexts raise SecurityError.
  }

  let htmlSnippet = '';
  try {
    htmlSnippet = document.documentElement ? document.documentElement.outerHTML.slice(0, 4000) : '';
  } catch (_) {}

  let textExcerpt = '';
  try {
    textExcerpt = document.body ? String(document.body.innerText || '').slice(0, 600) : '';
  } catch (_) {}

  let hasReactDevtools = false;
  try {
    hasReactDevtools = Boolean(window.__REACT_DEVTOOLS_GLOBAL_HOOK__);
  } catch (_) {}

  let hasNextData = false;
  try {
    hasNextData = Boolean(window.__NEXT_DATA__);
  } catch (_) {}

  const themeTokens = {};
  try {
    const isTransparent = (c) =>
      !c || c === 'transparent' || c === 'rgba(0, 0, 0, 0)';
    const surfaceNodes = [
      document.body,
      document.documentElement,
      document.querySelector('ytd-app, #app, #root, main, [role="main"], #content'),
    ].filter(Boolean);
    for (const sNode of surfaceNodes) {
      const st = window.getComputedStyle(sNode);
      if (!themeTokens.backgroundColor && !isTransparent(st.backgroundColor)) {
        themeTokens.backgroundColor = st.backgroundColor;
      }
      if (!themeTokens.textColor && st.color && st.color !== 'rgb(0, 0, 0)') {
        themeTokens.textColor = st.color;
      }
      if (!themeTokens.fontFamily && st.fontFamily) {
        themeTokens.fontFamily = st.fontFamily;
      }
    }
    if (!themeTokens.textColor && document.body) {
      themeTokens.textColor = window.getComputedStyle(document.body).color || '';
    }
    const headerEl = document.querySelector('header, nav, [role="banner"], #masthead');
    if (headerEl) {
      const hBg = window.getComputedStyle(headerEl).backgroundColor || '';
      if (!isTransparent(hBg)) themeTokens.headerBg = hBg;
    }
    const themeMeta = document.querySelector('meta[name="theme-color"]')?.getAttribute('content');
    if (themeMeta) {
      themeTokens.accentColor = themeMeta;
    } else {
      const btnCands = Array.from(document.querySelectorAll('button, [role="button"]')).slice(0, 20);
      for (const bEl of btnCands) {
        const bst = window.getComputedStyle(bEl);
        if (
          !isTransparent(bst.backgroundColor) &&
          bst.backgroundColor !== 'rgb(255, 255, 255)' &&
          bst.backgroundColor !== 'rgb(0, 0, 0)'
        ) {
          themeTokens.accentColor = bst.backgroundColor;
          break;
        }
      }
      if (!themeTokens.accentColor) {
        const linkEl = document.querySelector('a[href]');
        if (linkEl) {
          const lc = window.getComputedStyle(linkEl).color || '';
          if (lc && lc !== 'rgb(0, 0, 238)') themeTokens.accentColor = lc;
        }
      }
    }
  } catch (_) {}

  const sections = [];
  try {
    const secNodes = Array.from(
      document.querySelectorAll(
        'main h1, main h2, main h3, [role="main"] h2, [role="main"] h3, [role="main"] a[id*="title" i], [role="main"] a[title], article, section, [role="article"], [class*="card" i], h1, h2'
      )
    ).slice(0, 64);
    const seenSec = new Set();
    const skipNoise = /^(info|shopping|infoshopping|skip navigation|tap to unmute|try searching to get started)$/i;
    for (const node of secNodes) {
      if (!isVisible(node)) continue;
      const heading = (
        node.getAttribute?.('title') ||
        (node.querySelector ? node.querySelector('h1,h2,h3,a')?.innerText : null) ||
        node.innerText ||
        ''
      )
        .trim()
        .split('\n')[0]
        .slice(0, 120);
      if (!heading || heading.length < 2 || skipNoise.test(heading) || seenSec.has(heading)) continue;
      seenSec.add(heading);
      const cardContainer = node.closest?.(
        'article, [role="article"], li, [class*="card" i], [class*="renderer" i]'
      );
      const rawSummary = (
        (cardContainer ? cardContainer.innerText : '') ||
        node.innerText ||
        node.getAttribute?.('aria-label') ||
        ''
      )
        .trim()
        .replace(/\s+/g, ' ');
      const summary = rawSummary.slice(0, 220);
      if (/tap to unmute|restart your device/i.test(summary)) continue;
      const linkEl =
        node.tagName.toLowerCase() === 'a'
          ? node
          : node.querySelector?.('a[href]') || cardContainer?.querySelector?.('a[href]');
      sections.push({
        heading,
        summary,
        href: linkEl ? linkEl.getAttribute('href') || '' : '',
      });
      if (sections.length >= 24) break;
    }
  } catch (_) {}

  const structuredPayloads = [];
  try {
    for (const sNode of Array.from(
      document.querySelectorAll('script[type="application/ld+json"]')
    ).slice(0, 4)) {
      try {
        const parsed = JSON.parse((sNode.textContent || '').slice(0, 12000));
        if (parsed && typeof parsed === 'object') {
          structuredPayloads.push({ source: 'json_ld', data: parsed });
        }
      } catch (_) {}
    }
    if (window.__NEXT_DATA__ && typeof window.__NEXT_DATA__ === 'object') {
      const pp = window.__NEXT_DATA__?.props?.pageProps;
      if (pp && typeof pp === 'object') {
        structuredPayloads.push({ source: 'next_data', data: pp });
      }
    }
    const metaDesc = document.querySelector('meta[name="description"]')?.getAttribute('content');
    if (metaDesc) {
      themeTokens.metaDescription = metaDesc.slice(0, 240);
    }
  } catch (_) {}

  const structureTokens = Array.from(allNodes)
    .slice(0, 120)
    .map((el) => {
      const t = el.tagName ? el.tagName.toLowerCase() : 'node';
      const r = el.getAttribute ? el.getAttribute('role') || '' : '';
      return `${t}:${r}:${el.children ? el.children.length : 0}`;
    });

  let capturedCss = '';
  const stylesheetLinks = [];
  try {
    const MAX_CSS = 500000;
    const cssChunks = [];
    let cssLen = 0;
    const pushCss = (chunk) => {
      if (!chunk) return;
      const trimmed = chunk.trim();
      if (!trimmed || cssLen + trimmed.length + 1 > MAX_CSS) return;
      cssChunks.push(trimmed);
      cssLen += trimmed.length + 1;
    };
    const bodyCs = document.body ? window.getComputedStyle(document.body) : null;
    const rootCs = window.getComputedStyle(document.documentElement);
    const rootVars = [];
    for (let i = 0; i < rootCs.length && rootVars.length < 150; i++) {
      const prop = rootCs[i];
      if (prop && prop.startsWith('--')) {
        const val = rootCs.getPropertyValue(prop).trim();
        if (val && val.length <= 240) rootVars.push(`${prop}:${val};`);
      }
    }
    if (bodyCs) {
      pushCss(
        `.rx-shadow-body{margin:0;min-height:100%;background:${bodyCs.backgroundColor || 'transparent'};color:${bodyCs.color || 'inherit'};font-family:${bodyCs.fontFamily || 'system-ui,sans-serif'};font-size:${bodyCs.fontSize || '16px'};line-height:${bodyCs.lineHeight || '1.5'};${rootVars.join('')}}`
      );
    }
    for (const styleEl of Array.from(document.querySelectorAll('style')).slice(0, 120)) {
      pushCss(styleEl.textContent || '');
    }
    for (const sheet of Array.from(document.styleSheets || []).slice(0, 80)) {
      try {
        const rules = sheet.cssRules;
        if (!rules) continue;
        for (let i = 0; i < rules.length && i < 2500; i++) {
          pushCss(rules[i].cssText);
        }
      } catch (_) {
        if (sheet.href && /^https?:\/\//i.test(sheet.href)) {
          stylesheetLinks.push(sheet.href);
        }
      }
    }
    for (const linkEl of Array.from(document.querySelectorAll('link[rel="stylesheet"][href]')).slice(0, 20)) {
      try {
        const absHref = new URL(linkEl.getAttribute('href') || '', window.location.href).href;
        if (/^https?:\/\//i.test(absHref) && !stylesheetLinks.includes(absHref)) {
          stylesheetLinks.push(absHref);
        }
      } catch (_) {}
    }
    // Capture Web Component open Shadow DOM stylesheets so custom elements style accurately
    for (const host of Array.from(document.querySelectorAll('*')).slice(0, 1200)) {
      if (cssLen >= MAX_CSS) break;
      if (host.shadowRoot) {
        for (const srStyle of Array.from(host.shadowRoot.querySelectorAll('style'))) {
          pushCss(srStyle.textContent || '');
        }
      }
    }
    capturedCss = cssChunks.join('\n');
  } catch (_) {}

  let capturedHtml = '';
  try {
    if (document.body) {
      const clone = document.body.cloneNode(true);
      for (const bad of Array.from(
        clone.querySelectorAll('script,noscript,iframe,frame,frameset,object,embed,applet,style,link,meta,base')
      )) {
        bad.remove();
      }
      for (const el of Array.from(clone.querySelectorAll('*'))) {
        const tag = el.tagName.toLowerCase();
        const isSvgAsset = tag === 'svg' || tag === 'defs' || tag === 'symbol' || tag === 'path' || Boolean(el.closest('svg,defs'));
        if (!isSvgAsset && (el.hasAttribute('hidden') || el.style?.display === 'none')) {
          if (!el.querySelector('main, header, nav, form, article, section')) {
            el.remove();
            continue;
          }
          el.removeAttribute('hidden');
        }
        for (const attr of Array.from(el.attributes || [])) {
          const name = attr.name.toLowerCase();
          if (name.startsWith('on') || name === 'srcdoc' || name === 'ping') {
            el.removeAttribute(attr.name);
          } else if (
            (name === 'href' || name === 'src' || name === 'action' || name === 'poster') &&
            /^\s*(javascript|vbscript):/i.test(attr.value || '')
          ) {
            el.removeAttribute(attr.name);
          }
        }
        if (tag === 'img' || tag === 'source') {
          const rawSrc = el.getAttribute('src') || el.getAttribute('data-src') || el.getAttribute('data-thumb') || '';
          if (rawSrc && !/^(data:|blob:|javascript:)/i.test(rawSrc)) {
            try {
              el.setAttribute('src', new URL(rawSrc, window.location.href).href);
            } catch (_) {}
          }
        }
      }
      const rawBody = clone.innerHTML;
      const MAX_HTML = 580000;
      if (rawBody.length <= MAX_HTML) {
        capturedHtml = `<div class="rx-shadow-body">${rawBody}</div>`;
      } else {
        // Trim strictly on complete tag closure so partial open tags never escape as literal text
        const cutPos = rawBody.lastIndexOf('>', MAX_HTML);
        const safeSlice = cutPos > 0 ? rawBody.slice(0, cutPos + 1) : '';
        capturedHtml = `<div class="rx-shadow-body">${safeSlice}</div>`;
      }
    }
  } catch (_) {}

  return {
    title: document.title || '',
    html_snippet: htmlSnippet,
    captured_html: capturedHtml,
    captured_css: capturedCss,
    stylesheet_links: stylesheetLinks.slice(0, 20),
    dom_depth: document.body ? maxDepth(document.body, 1) : 1,
    dom_node_count: allNodes.length,
    structure_tokens: structureTokens,
    theme_tokens: themeTokens,
    sections,
    structured_payloads: structuredPayloads,
    text_excerpt: textExcerpt,
    controls,
    forms,
    dialogs_open: dialogsOpen,
    scripts,
    stylesheets,
    runtime_markers: {
      has_react_root: hasReactRoot,
      has_react_devtools: hasReactDevtools,
      has_next_data: hasNextData,
      has_vue_app: hasVueApp,
      has_ng_version: Boolean(document.querySelector('[ng-version]')),
      tailwind_utility_hits: twHits,
    },
    local_keys: localKeys,
    session_keys: sessionKeys,
  };
}
