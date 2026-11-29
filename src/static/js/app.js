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
});

document.addEventListener('error', function (event) {
  const imagem = event.target;
  if (!(imagem instanceof HTMLImageElement) || !imagem.dataset.fallback || imagem.dataset.fallbackApplied) {
    return;
  }

  imagem.dataset.fallbackApplied = 'true';
  imagem.src = imagem.dataset.fallback;
}, true);
