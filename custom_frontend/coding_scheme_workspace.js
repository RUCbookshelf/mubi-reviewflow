/* Coding-scheme CRUD owns its asynchronous task boundary. The public loadDims
   adapter keeps page navigation and the coding workbench independent of it. */
(function () {
  'use strict';
  let loadVersion = 0, mutation = null;
  function context() {
    if (!S.task) return null;
    const token = AUTH_TOKEN, version = S.taskVersion, taskId = S.task.task_id, screener = S.screener;
    return {
      base: '/api/tasks/' + encodeURIComponent(taskId),
      query: screener ? '?screener=' + encodeURIComponent(screener) : '',
      current: () => token === AUTH_TOKEN && version === S.taskVersion && taskId === S.task?.task_id && screener === S.screener
    };
  }
  function begin(scope) {
    if (!scope?.current() || mutation?.current()) return false;
    mutation = scope;
    return true;
  }
  function end(scope) { if (mutation === scope) mutation = null; }

  async function loadDims() {
    const scope = context(), ticket = ++loadVersion, body = $('#dimBody');
    body.replaceChildren();
    if (!scope) { body.append(el('tr', {}, el('td', {colspan:'4', class:'hint', text:T('请先选择任务。')}))); return; }
    const current = () => scope.current() && ticket === loadVersion;
    const loading = el('tr',{},el('td',{colspan:'4',class:'hint',role:'status',text:T('加载中…')}));
    body.append(loading);
    let dims;
    try { dims = (await api(scope.base + '/coding/dimensions' + scope.query)).dimensions; }
    catch (error) {
      if (current()) body.replaceChildren(el('tr',{},el('td',{colspan:'4',class:'hint',role:'alert'},
        T('载入失败：') + error.message+' ',el('button',{type:'button',class:'btn b-out',text:T('重试'),onclick:loadDims}))));
      return;
    }
    if (!current()) return;
    body.replaceChildren();
    S.dims = dims;
    if (!dims.length) { body.append(el('tr', {}, el('td', {colspan:'4', class:'hint', text:T('方案为空 —— 下方添加第一个维度。')}))); return; }
    const typeLabel = {choice:'单选', text:'填空'};
    for (const dimension of dims) {
      const rename = el('button', {class:'btn b-out sm', style:'margin-right:6px', text:T('改名'), onclick:async () => {
        if (!begin(scope)) return;
        try {
          const name = await RFConfirm({title:T('重命名'), message:T('新的维度名称：'), input:true, value:dimension.name, danger:false});
          if (!name || !scope.current()) return;
          if (name !== dimension.name) {
            await api(scope.base + '/coding/dimensions/' + dimension.id + scope.query, {method:'PUT', body:{name}});
            if (!scope.current()) return;
            toast(T('已将维度「{0}」改名为「{1}」', dimension.name, name), 'inc');
          }
          end(scope);
          await loadDims();
        } catch (error) { if (scope.current()) toast(error.message, 'warn'); }
        finally { end(scope); }
      }});
      const describe = el('button', {class:'btn b-out sm', style:'margin-right:6px', text:T('描述'), onclick:async () => {
        if (!begin(scope)) return;
        try {
          /* 服务器拒了就带着原文字重开弹框，原因写进弹框正文（模态框
             盖住 toast，正文是用户看得见的那一层）；改到能存上为止。 */
          let value = dimension.description || '', refusal = null;
          while (true) {
            const description = await RFConfirm({title:T('编辑描述'),
              message: refusal ? T('维度的描述：') + '\n' + refusal : T('维度的描述：'),
              input:true, value, danger:false});
            if (typeof description !== 'string' || !scope.current()) return;
            if (description === (dimension.description || '')) break;
            value = description;
            try {
              await api(scope.base + '/coding/dimensions/' + dimension.id + scope.query, {method:'PUT', body:{description}});
              if (!scope.current()) return;
              toast(T('已更新维度「{0}」', dimension.name), 'inc');
              break;
            } catch (error) { if (!scope.current()) return; refusal = error.message; }
          }
          end(scope);
          await loadDims();
        } finally { end(scope); }
      }});
      const remove = el('button', {class:'btn b-out sm', text:T('删除'), onclick:async () => {
        if (!begin(scope)) return;
        try {
          if (!await RFConfirm({message:T('删除维度「{0}」？其编码值与备注将一并删除。', dimension.name)}) || !scope.current()) return;
          await api(scope.base + '/coding/dimensions/' + dimension.id + scope.query, {method:'DELETE'});
          if (!scope.current()) return;
          toast(T('已删除维度「{0}」', dimension.name), 'exc');
          end(scope);
          await loadDims();
        } catch (error) { if (scope.current()) toast(error.message, 'warn'); }
        finally { end(scope); }
      }});
      body.append(el('tr', {},
        el('td', {translate:'no'}, el('b', {text:dimension.name}), dimension.description ? el('div', {class:'hint', style:'margin:2px 0 0', text:dimension.description}) : null),
        el('td', {text:T(dimension.multi_select ? '多选' : typeLabel[dimension.dtype] || dimension.dtype) + (dimension.unit ? '（' + dimension.unit + '）' : '')}),
        el('td', {translate:'no'}, dimension.options?.length ? dimension.options.map(option => el('span', {class:'chip', text:option})) : el('span', {class:'hint', text:'—'})),
        el('td', {}, rename, describe, remove)));
    }
  }
  $('#addDimBtn').addEventListener('click', async () => {
    const scope = context();
    if (!scope) { toast(T('请先选择任务'), 'warn'); return; }
    const name = $('#dimName').value.trim();
    if (!name) { toast(T('维度名不能为空'), 'warn'); return; }
    const dtype = $('#dimType').value, rawName = $('#dimName').value, rawOptions = $('#dimOpts').value;
    const options = rawOptions.split(/[,，]/).map(value => value.trim()).filter(Boolean);
    const body = {name, dtype:dtype === 'text' ? 'text' : 'choice', options:dtype === 'text' ? [] : options, multi_select:dtype === 'multi'};
    if (!begin(scope)) return;
    try {
      await api(scope.base + '/coding/dimensions' + scope.query, {method:'POST', body});
      if (!scope.current()) return;
      if ($('#dimName').value === rawName) $('#dimName').value = '';
      if ($('#dimOpts').value === rawOptions) $('#dimOpts').value = '';
      toast(T('已添加维度「{0}」', name), 'inc');
      end(scope);
      await loadDims();
    } catch (error) { if (scope.current()) toast(error.message, 'warn'); }
    finally { end(scope); }
  });
  $('#schemeExport2').addEventListener('click', async () => {
    const scope = context();
    if (!scope) { toast(T('请先选择任务'), 'warn'); return; }
    try {
      const scheme = await api(scope.base + '/coding/scheme' + scope.query);
      if (!scope.current()) return;
      saveJson('coding_scheme.json', scheme);
      toast(T('已导出方案（{0} 个维度）', scheme.dimensions.length), 'inc');
    } catch (error) { if (scope.current()) toast(error.message, 'warn'); }
  });
  $('#schemeImportBtn').addEventListener('click', () => $('#schemeFile').click());
  $('#schemeFile').addEventListener('change', async event => {
    const file = event.target.files[0], scope = context();
    event.target.value = '';
    if (!file) return;
    if (!scope) { toast(T('请先选择任务'), 'warn'); return; }
    if (!begin(scope)) return;
    try {
      const scheme = JSON.parse(await file.text());
      if (!scope.current()) return;
      const result = await api(scope.base + '/coding/scheme' + scope.query, {method:'POST', body:{scheme, replace:true}});
      if (!scope.current()) return;
      toast(T('已导入 {0} 个维度（整体替换）', result.imported), 'inc');
      end(scope);
      await loadDims();
    } catch (error) { if (scope.current()) toast(T('导入失败：') + error.message, 'warn'); }
    finally { end(scope); }
  });
  window.loadDims = loadDims;
})();
