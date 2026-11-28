// Ismael Pessoa — JavaScript de apoio (frontend leve)
// O reconhecimento facial real será integrado posteriormente com OpenCV.

document.addEventListener('DOMContentLoaded', function() {
  console.log('Ismael IA — frontend carregado');
  // Placeholder para futura integração com câmera + reconhecimento facial
});

document.addEventListener('error', function(event) {
  const imagem = event.target;
  if (!(imagem instanceof HTMLImageElement) || !imagem.dataset.fallback || imagem.dataset.fallbackApplied) {
    return;
  }

  imagem.dataset.fallbackApplied = 'true';
  imagem.src = imagem.dataset.fallback;
}, true);
