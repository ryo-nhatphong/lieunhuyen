/* Name review uses the current workspace's project and the shared film dictionary. */
document.addEventListener('DOMContentLoaded', () => {
  const panel = el('filmNamePanel');
  const notice = el('nameReviewNotice');
  const queue = el('filmNameResults');
  const dictionary = el('filmNameDictionaryResults');
  const T = (k) => (window.t ? window.t(k) : k);
  const TF = (k, vars = {}) => Object.entries(vars).reduce((s, [a, b]) => s.replaceAll('{' + a + '}', String(b)), T(k));
  let blocked = null, refreshId = 0;
  const drafts = new Map();

  function hideNotice() {
    blocked = null;
    notice.hidden = true;
  }

  function noticeText(count, indices) {
    const preview = indices.slice(0, 8).join(', ');
    const numberLine = preview ? TF('fn.blockIndices', {indices: preview}) : '';
    el('nameReviewNoticeText').textContent = TF('fn.blockCount', {n: count}) + numberLine;
  }

  window.showNameReviewBlock = (detail, pid) => {
    if (detail?.code !== 'NAME_REVIEW_REQUIRED') return false;
    if (state.project?.id !== pid) return true;
    blocked = {
      pid,
      cueIds: new Set(Array.isArray(detail.cue_ids) ? detail.cue_ids : []),
    };
    noticeText(detail.pending_count, Array.isArray(detail.cue_indices) ? detail.cue_indices : []);
    notice.hidden = false;
    el('btnOpenBlockedNameReview').focus({preventScroll: true});
    return true;
  };
  window.clearNameReviewNotice = (pid) => {
    if (!pid || blocked?.pid === pid) hideNotice();
  };
  window.resetNameReviewUI = () => {
    hideNotice();
    ++refreshId;
    drafts.clear();
    if (panel.open) panel.close();
  };

  async function request(pid, route, body) {
    const options = body ? {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)} : {};
    const response = await fetch('/api/projects/' + encodeURIComponent(pid) + '/' + route, options);
    const data = await response.json();
    if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : T('fn.errCheck'));
    return data;
  }

  function control(label, action, primary = false) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = primary ? 'btn btn-primary' : 'btn btn-sm';
    button.textContent = label;
    button.onclick = async () => {
      button.disabled = true;
      try { await action(); } catch (error) { showToast(error.message, true); }
      finally { button.disabled = false; }
    };
    return button;
  }

  function line(parent, tag, text, className = '') {
    const node = document.createElement(tag);
    if (className) node.className = className;
    node.textContent = text;
    parent.append(node);
    return node;
  }

  async function refresh(search = false, autofocus = false) {
    if (!state.project || !panel.open) return;
    const pid = state.project.id;
    const id = ++refreshId;
    const zh = el('filmZh').value.trim();
    const data = await request(pid, 'names' + (search ? '?zh=' + encodeURIComponent(zh) : ''));
    if (state.project?.id !== pid || id !== refreshId || !panel.open) return;
    el('filmScope').value = data.scope;
    queue.replaceChildren();
    dictionary.replaceChildren();
    const thisProject = data.affected.filter(c => c.project_id === pid);
    if (blocked?.pid === pid) {
      if (!thisProject.length) {
        hideNotice();
      } else {
        noticeText(thisProject.length, thisProject.map(c => c.index));
      }
    }
    const weight = (c) => c.project_id !== pid ? 2 : blocked?.cueIds.has(c.cue_id) ? 0 : 1;
    const affected = [...data.affected].sort((a,b) => weight(a) - weight(b) || a.index - b.index);
    line(queue, 'p', TF('fn.needReview', {n: affected.length}), 'name-review-count');
    if (data.unreadable_projects) {
      line(queue, 'p', TF('fn.partialReview', {n: data.unreadable_projects}), 'name-review-expected');
    }
    if (!affected.length) line(queue, 'p', T('fn.allClear'), 'name-review-clear');
    let firstInput = null;
    for (const c of affected) {
      const card = document.createElement('article');
      card.className = 'name-review-card';
      queue.append(card);
      line(card, 'strong', c.title + ' · ' + T('fn.cueLabel') + ' ' + c.index);
      line(card, 'p', c.source, 'name-review-source');
      line(card, 'p', T('fn.expected') + ' ' + c.expected.join(', '), 'name-review-expected');
      const input = document.createElement('textarea');
      input.setAttribute('aria-label', TF('fn.editCue', {n: c.index}));
      input.rows = 2;
      const draftKey = JSON.stringify([c.project_id, c.cue_id, c.text]);
      input.value = drafts.get(draftKey) ?? c.text;
      input.addEventListener('input', () => drafts.set(draftKey, input.value));
      if (!firstInput) firstInput = input;
      const actions = document.createElement('div');
      actions.className = 'name-review-card-actions';
      card.append(input, actions);
      actions.append(control(T('fn.approve'), async () => {
        await window.cinePrepareClose?.();
        if (state.project?.id !== pid || !panel.open) return;
        const saved = await request(c.project_id, 'name-review', {cue_id: c.cue_id, previous: c.text, text: input.value});
        drafts.delete(draftKey);
        if (state.project?.id === saved.id) {state.project = saved; renderAllViews();}
        await refresh(false, true);
      }, true));
    }
    function suggest(z, v) { el('filmZh').value = z; el('filmVi').value = v; }
    const row = (text) => line(dictionary, 'p', text);
    for (const r of data.rules) row(r.zh+' → '+r.vi+' · '+(r.locked?T('fn.locked'):T('fn.autoLearned')));
    for (const r of data.evidence) {
      const item = row(r.zh+' → '+r.vi+' · '+TF('fn.cuesCount',{n:r.count}));
      item.title = r.sample;
      item.append(control(T('fn.pickName'), () => suggest(r.zh,r.vi)));
    }
    for (const r of data.history) row(r.vi+' · '+TF('fn.historyCount',{n:r.count})).append(control(T('fn.pick'), () => suggest(zh,r.vi)));
    if (search && !data.history.length) row(T('fn.noHistory'));
    if (autofocus) (firstInput || el('btnCloseNameReview')).focus({preventScroll: !firstInput});
  }

  function bind(id, action) {
    el(id).onclick = async () => {
      if (!state.project) return;
      try { await action(); } catch (e) { showToast(e.message,true); }
    };
  }
  async function openReview() {
    if (!panel.open) {
      queue.textContent = T('fn.loading');
      dictionary.replaceChildren();
      panel.showModal();
    }
    try { await refresh(false, true); }
    catch (e) {
      if (panel.open) queue.textContent = e.message;
      throw e;
    }
  }
  for (const id of ['btnOpenNameReview', 'btnOpenNameReviewSettings', 'btnOpenBlockedNameReview']) bind(id, openReview);
  el('btnDismissNameReviewNotice').onclick = hideNotice;
  bind('findFilmNames', () => refresh(true));
  bind('reviewFilmNames', () => refresh());
  bind('saveFilmScope', async () => {
    const id = state.project.id;
    const updated = await request(id,'name-scope',{scope:el('filmScope').value.trim()});
    if (state.project?.id !== id) return;
    state.project = updated;
    if (typeof syncTmProjectUI === 'function') syncTmProjectUI();
    await refresh();
  });
  bind('lockFilmName', async () => {
    await request(state.project.id,'names',{zh:el('filmZh').value.trim(),vi:el('filmVi').value.trim()});
    await refresh();
  });
});
