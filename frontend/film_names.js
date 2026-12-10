/* Name review uses the current workspace's project and the shared film dictionary. */
document.addEventListener('DOMContentLoaded', () => {
  const panel = el('filmNamePanel');
  const T = (k) => (window.t ? window.t(k) : k);
  const TF = (k, vars = {}) => Object.entries(vars).reduce((s, [a, b]) => s.replaceAll('{' + a + '}', String(b)), T(k));
  async function request(pid, route, body) {
    const options = body ? {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)} : {};
    const response = await fetch('/api/projects/' + encodeURIComponent(pid) + '/' + route, options);
    const data = await response.json();
    if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : T('fn.errCheck'));
    return data;
  }
  function control(label, action) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = label;
    button.onclick = async () => {
      button.disabled = true;
      try { await action(); } catch (error) { showToast(error.message, true); }
      finally { button.disabled = false; }
    };
    return button;
  }
  async function refresh(search = false) {
    if (!state.project) return;
    const pid = state.project.id;
    const zh = el('filmZh').value.trim();
    const data = await request(pid, 'names' + (search ? '?zh=' + encodeURIComponent(zh) : ''));
    if (state.project?.id !== pid) return;
    el('filmScope').value = data.scope;
    const box = el('filmNameResults');
    box.replaceChildren();
    function row(text) {
      const line = document.createElement('p');
      line.textContent = text;
      box.append(line);
      return line;
    }
    function suggest(z, v) { el('filmZh').value = z; el('filmVi').value = v; }
    for (const r of data.rules) row(r.zh+' → '+r.vi+' · '+(r.locked?T('fn.locked'):T('fn.autoLearned')));
    for (const r of data.evidence) {
      const line = row(r.zh+' → '+r.vi+' · '+TF('fn.cuesCount',{n:r.count}));
      line.title = r.sample;
      line.append(control(T('fn.pickName'), () => suggest(r.zh,r.vi)));
    }
    for (const r of data.history) row(r.vi+' · '+TF('fn.historyCount',{n:r.count})).append(control(T('fn.pick'), () => suggest(zh,r.vi)));
    if (search && !data.history.length) row(T('fn.noHistory'));
    row(TF('fn.needReview',{n:data.affected.length}));
    for (const c of data.affected) {
      const line = row(c.title+' · '+T('fn.cueLabel')+' '+c.index+' · '+c.source+' · '+T('fn.expected')+' '+c.expected.join(', '));
      const input = document.createElement('textarea');
      input.value = c.text;
      line.append(input,control(T('fn.approve'), async () => {
        const saved = await request(c.project_id,'name-review',{cue_id:c.cue_id,previous:c.text,text:input.value});
        if(state.project.id===saved.id){state.project=saved;renderAllViews();}
        await refresh();
      }));
    }
  }
  panel.ontoggle = () => { if (panel.open) refresh().catch(e => showToast(e.message,true)); };
  function bind(id, action) {
    el(id).onclick = async () => {
      if (!state.project) return;
      try { await action(); } catch (e) { showToast(e.message,true); }
    };
  }
  bind('findFilmNames', () => refresh(true));
  bind('reviewFilmNames', () => refresh());
  bind('saveFilmScope', async () => {
    state.project = await request(state.project.id,'name-scope',{scope:el('filmScope').value.trim()});
    await refresh();
  });
  bind('lockFilmName', async () => {
    await request(state.project.id,'names',{zh:el('filmZh').value.trim(),vi:el('filmVi').value.trim()});
    await refresh();
  });
});
