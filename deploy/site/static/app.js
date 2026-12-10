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

// Medicine catalog: bounded prefix search; discard stale responses.
document.querySelectorAll('[data-medicine-search]').forEach(widget => {
  const query = widget.querySelector('[data-medicine-query]');
  const results = widget.querySelector('[data-medicine-results]');
  const info = widget.querySelector('[data-medicine-info]');
  let timer, generation = 0, controller;
  let medicines = [];
  function reset(message) {
    medicines = [];
    results.replaceChildren(new Option(message, ''));
    info.textContent = '';
  }
  query.addEventListener('input', () => {
    clearTimeout(timer);
    if (controller) controller.abort();
    const current = ++generation, term = query.value.trim();
    reset(term.length < 3 ? 'Enter at least 3 characters' : 'Searching…');
    if (term.length < 3) return;
    timer = setTimeout(async () => {
      controller = new AbortController();
      try {
        const url = new URL(widget.dataset.medicineSearch, location.origin);
        url.searchParams.set('q', term);
        const response = await fetch(url, {credentials:'same-origin', cache:'no-store', signal:controller.signal});
        if (!response.ok || response.redirected) throw new Error('Unavailable');
        const data = await response.json();
        if (current !== generation) return;
        reset(data.length ? 'Select medicine' : 'No matches');
        medicines = data;
        data.forEach(m => results.add(new Option(`${m.medicine_name} — ${m.medicine_id} (${m.medicine_type || 'Unknown type'})`, m.medicine_id)));
      } catch (error) {
        if (current === generation && error.name !== 'AbortError') reset('Search unavailable; edit query to retry');
      }
    }, 350);
  });
  results.addEventListener('change', () => {
    const m = medicines.find(item => item.medicine_id === results.value);
    info.textContent = m ? `${m.medicine_type || 'Unknown type'} · Strength: ${m.strength || 'Unknown'} ${m.unit}` : '';
  });
});
