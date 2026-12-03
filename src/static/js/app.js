// Ismael Pessoa — JavaScript de apoio (frontend leve)

document.addEventListener('DOMContentLoaded', function () {
  const header = document.getElementById('siteHeader');
  if (!header) return;

  // Menu do celular
  const botao = header.querySelector('.menu-toggle');
  if (botao) {
    botao.addEventListener('click', function () {
      const aberto = header.classList.toggle('nav-aberta');
      botao.setAttribute('aria-expanded', aberto ? 'true' : 'false');
      botao.setAttribute('aria-label', aberto ? 'Fechar menu' : 'Abrir menu');
    });
    header.querySelectorAll('.site-nav a').forEach(function (link) {
      link.addEventListener('click', function () {
        header.classList.remove('nav-aberta');
        botao.setAttribute('aria-expanded', 'false');
      });
    });
  }

  // Na home, o cabeçalho fica transparente sobre a foto e escurece ao rolar
  function atualizarCabecalho() {
    header.classList.toggle('is-scrolled', window.scrollY > 40);
  }
  atualizarCabecalho();
  window.addEventListener('scroll', atualizarCabecalho, { passive: true });

  const lightbox = document.getElementById('photo-lightbox');
  if (!lightbox) return;

  const image = document.getElementById('photo-lightbox-image');
  const stage = document.getElementById('photo-lightbox-stage');
  const count = document.getElementById('photo-lightbox-count');
  const triggers = Array.from(document.querySelectorAll('[data-photo-src]'));
  const previous = lightbox.querySelector('[data-lightbox-previous]');
  const next = lightbox.querySelector('[data-lightbox-next]');
  const close = lightbox.querySelector('[data-lightbox-close]');
  let activeIndex = 0;
  let activeTrigger = null;
  let zoom = 1;

  function atualizarZoom() {
    image.style.transform = 'scale(' + zoom + ')';
  }

  function mostrarFoto(index) {
    activeIndex = (index + triggers.length) % triggers.length;
    const trigger = triggers[activeIndex];
    image.src = trigger.dataset.photoSrc;
    image.alt = 'Prévia protegida ampliada, foto ' + (activeIndex + 1);
    count.textContent = (activeIndex + 1) + ' de ' + triggers.length;
    previous.disabled = triggers.length < 2;
    next.disabled = triggers.length < 2;
    zoom = 1;
    atualizarZoom();
    stage.scrollTo({ top: 0, left: 0 });
  }

  triggers.forEach(function (trigger, index) {
    trigger.addEventListener('click', function () {
      activeTrigger = trigger;
      mostrarFoto(index);
      lightbox.showModal();
      close.focus();
    });
  });

  lightbox.querySelector('[data-zoom-in]').addEventListener('click', function () {
    zoom = Math.min(3, zoom + 0.25);
    atualizarZoom();
  });
  lightbox.querySelector('[data-zoom-out]').addEventListener('click', function () {
    zoom = Math.max(1, zoom - 0.25);
    atualizarZoom();
  });
  lightbox.querySelector('[data-zoom-reset]').addEventListener('click', function () {
    zoom = 1;
    atualizarZoom();
    stage.scrollTo({ top: 0, left: 0, behavior: 'smooth' });
  });
  previous.addEventListener('click', function () { mostrarFoto(activeIndex - 1); });
  next.addEventListener('click', function () { mostrarFoto(activeIndex + 1); });
  close.addEventListener('click', function () { lightbox.close(); });
  lightbox.addEventListener('click', function (event) {
    if (event.target === lightbox) lightbox.close();
  });
  lightbox.addEventListener('close', function () {
    if (activeTrigger) activeTrigger.focus();
  });
  lightbox.addEventListener('keydown', function (event) {
    if (event.key === 'ArrowLeft') {
      event.preventDefault();
      mostrarFoto(activeIndex - 1);
    } else if (event.key === 'ArrowRight') {
      event.preventDefault();
      mostrarFoto(activeIndex + 1);
    } else if (event.key === '+' || event.key === '=') {
      zoom = Math.min(3, zoom + 0.25);
      atualizarZoom();
    } else if (event.key === '-') {
      zoom = Math.max(1, zoom - 0.25);
      atualizarZoom();
    }
  });
  stage.addEventListener('wheel', function (event) {
    event.preventDefault();
    zoom = Math.min(3, Math.max(1, zoom + (event.deltaY < 0 ? 0.1 : -0.1)));
    atualizarZoom();
  }, { passive: false });
});

document.addEventListener('error', function (event) {
  const imagem = event.target;
  if (!(imagem instanceof HTMLImageElement) || !imagem.dataset.fallback || imagem.dataset.fallbackApplied) {
    return;
  }

  imagem.dataset.fallbackApplied = 'true';
  imagem.src = imagem.dataset.fallback;
}, true);
