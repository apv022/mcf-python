// Mounts the figures of a page. The static form stays in place if that fails.
(() => {
  const escaped = (text) => {
    const box = document.createElement('div');
    box.textContent = text;
    return box.innerHTML;
  };
  for (const element of document.querySelectorAll('.mcf-figure[data-figure]')) {
    try {
      const { rich, assets, rows } = JSON.parse(element.dataset.figureContext);
      // The compiler rendered and sanitized every string in `rich`.
      const renderRich = (target, source, inline) => {
        const html = (rich[source] ?? escaped(source)).trim();
        const single = inline && /^<p>((?:(?!<p>)[\s\S])*)<\/p>$/.exec(html);
        target.innerHTML = single ? single[1] : html;
      };
      window.MCFFigures.mountFigure(element, JSON.parse(element.dataset.figure), {
        renderRich,
        resolveAsset: (target) => assets[target] ?? null,
        datasets: rows,
      });
    } catch (error) {
      console.error(`Figure ${element.dataset.mcfFigure} stays static:`, error);
    }
  }
})();
