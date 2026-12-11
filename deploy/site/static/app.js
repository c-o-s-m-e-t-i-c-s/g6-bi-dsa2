document.querySelectorAll('.tabs button').forEach(b=>b.onclick=()=>{document.querySelectorAll('.tabs button,.tp').forEach(e=>e.classList.remove('on'));b.classList.add('on');document.getElementById(b.dataset.t).classList.add('on')});
const bg=document.querySelector('.burger');if(bg)bg.onclick=()=>{const u=document.querySelector('.nav ul');u.classList.toggle('open');bg.setAttribute('aria-expanded',u.classList.contains('open'))};
document.querySelectorAll('[data-role]').forEach(b=>b.onclick=()=>{document.querySelectorAll('[data-role]').forEach(x=>x.classList.remove('on'));b.classList.add('on');document.querySelector('[name=role]').value=b.dataset.role});

// Load only the opened patient section; never persist clinical data in browser storage.
document.querySelectorAll('[data-patient-section]').forEach(panel => {
  const content = panel.querySelector('[data-section-content]');
  let loaded = false, loading = false;
  async function load() {
    if (!panel.open || loaded || loading) return;
    loading = true;
    content.textContent = 'Loading records…';
    try {
      const response = await fetch(panel.dataset.patientSection, {credentials: 'same-origin', cache: 'no-store'});
      if (response.redirected || !response.ok) throw new Error('Unavailable');
      content.innerHTML = await response.text();
      loaded = true;
    } catch (_) {
      content.textContent = 'Unable to load records. ';
      const retry = document.createElement('button');
      retry.type = 'button'; retry.textContent = 'Retry'; retry.onclick = load;
      content.appendChild(retry);
    } finally { loading = false; }
  }
  panel.addEventListener('toggle', load);
});

// Browse medicines by type, in bounded pages.
document.querySelectorAll('[data-medicine-search]').forEach(widget => {
  const type = widget.querySelector('[data-medicine-type]');
  const results = widget.querySelector('[data-medicine-results]');
  const info = widget.querySelector('[data-medicine-info]');
  const prev = widget.querySelector('[data-medicine-prev]');
  const next = widget.querySelector('[data-medicine-next]');
  const status = widget.querySelector('[data-medicine-page]');
  const save = widget.closest('form').querySelector('button.btn');
  let page = 1, generation = 0, controller, medicines = [];
  async function load(target) {
    if (controller) controller.abort();
    const current = ++generation;
    results.replaceChildren(new Option(type.value ? 'Loading…' : 'Select type first', ''));
    results.disabled = prev.disabled = next.disabled = save.disabled = true;
    info.textContent = status.textContent = ''; medicines = [];
    if (!type.value) return;
    controller = new AbortController();
    try {
      const url = new URL(widget.dataset.medicineSearch, location.origin);
      url.searchParams.set('type', type.value); url.searchParams.set('page', target);
      const response = await fetch(url, {credentials:'same-origin',cache:'no-store',signal:controller.signal});
      if (!response.ok || response.redirected) throw new Error('Unavailable');
      const data = await response.json();
      if (current !== generation) return;
      page = target; medicines = data.items;
      results.replaceChildren(new Option(medicines.length ? 'Select medicine' : 'No medicines', ''));
      medicines.forEach(m => results.add(new Option(`${m.medicine_name} — ${m.strength || 'Unknown'} ${m.unit} (${m.medicine_id})`,m.medicine_id)));
      results.disabled = !medicines.length; prev.disabled = page <= 1; next.disabled = !data.more;
      status.textContent = `Page ${page}`;
    } catch (error) {
      if (current === generation && error.name !== 'AbortError') { status.textContent = 'Unavailable — retry'; next.disabled = false; next.textContent = 'Retry'; next.dataset.retry = target; }
    }
  }
  type.addEventListener('change', () => { delete next.dataset.retry; next.textContent='Next'; load(1); });
  prev.addEventListener('click', () => load(page-1));
  next.addEventListener('click', () => { const target=Number(next.dataset.retry || page+1); delete next.dataset.retry; next.textContent='Next'; load(target); });
  results.addEventListener('change', () => {
    const m = medicines.find(item => item.medicine_id === results.value);
    save.disabled = !m;
    info.textContent = m ? `${m.medicine_type} · Strength: ${m.strength || 'Unknown'} ${m.unit}` : '';
  });
  load(1);
});
