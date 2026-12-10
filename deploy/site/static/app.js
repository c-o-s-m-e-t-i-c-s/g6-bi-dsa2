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
