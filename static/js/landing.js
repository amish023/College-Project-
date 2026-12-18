// Option C: Futuristic AI Platform Landing Page Interactions & Motion
document.addEventListener('DOMContentLoaded', () => {
  const prefersReduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  // 1. Floating Glass Navbar Scroll State + Mobile Menu Collapse
  const navbar = document.getElementById('landingNavbar');
  if (navbar) {
    const syncNav = () => {
      navbar.classList.toggle('scrolled', window.scrollY > 24);
    };
    window.addEventListener('scroll', syncNav, { passive: true });
    syncNav();
  }

  const navCollapseEl = document.getElementById('landingNavCollapse');
  if (navCollapseEl && window.bootstrap) {
    navCollapseEl.querySelectorAll('a.fut-nav-link').forEach((link) => {
      link.addEventListener('click', () => {
        if (navCollapseEl.classList.contains('show')) {
          bootstrap.Collapse.getOrCreateInstance(navCollapseEl).hide();
        }
      });
    });
  }

  // 2. Scroll-Triggered Section Reveals
  const revealEls = document.querySelectorAll('.fut-reveal');
  if (!prefersReduced && 'IntersectionObserver' in window) {
    const io = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.add('visible');
            io.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.1 }
    );
    revealEls.forEach((el) => io.observe(el));
  } else {
    revealEls.forEach((el) => el.classList.add('visible'));
  }

  // 3. Subtle 3D Mouse Tilt on Hero Dashboard (Desktop, Motion Safe)
  const stage = document.querySelector('.hero-3d-stage');
  const heroCard = document.querySelector('.hero-dashboard-3d');
  if (!prefersReduced && stage && heroCard && window.matchMedia('(min-width: 992px)').matches) {
    stage.addEventListener('mousemove', (e) => {
      const rect = stage.getBoundingClientRect();
      const x = (e.clientX - rect.left) / rect.width - 0.5;
      const y = (e.clientY - rect.top) / rect.height - 0.5;
      const rotY = -7 + x * 9;
      const rotX = 3 - y * 7;
      heroCard.style.transform = `rotateY(${rotY.toFixed(2)}deg) rotateX(${rotX.toFixed(2)}deg)`;
    });
    stage.addEventListener('mouseleave', () => {
      heroCard.style.transform = 'rotateY(-7deg) rotateX(3deg)';
    });
  }

  // 4. Gentle Neural Network Particle Background
  const bgCanvas = document.getElementById('neuralBgCanvas');
  if (bgCanvas && !prefersReduced) {
    const ctx = bgCanvas.getContext('2d');
    let nodes = [];
    let rafId = null;

    const initNodes = () => {
      bgCanvas.width = window.innerWidth;
      bgCanvas.height = window.innerHeight;
      const count = window.innerWidth < 768 ? 18 : 34;
      nodes = Array.from({ length: count }, () => ({
        x: Math.random() * bgCanvas.width,
        y: Math.random() * bgCanvas.height,
        vx: (Math.random() - 0.5) * 0.35,
        vy: (Math.random() - 0.5) * 0.35
      }));
    };

    const drawNeural = () => {
      ctx.clearRect(0, 0, bgCanvas.width, bgCanvas.height);
      for (let i = 0; i < nodes.length; i++) {
        const a = nodes[i];
        a.x += a.vx;
        a.y += a.vy;
        if (a.x < 0 || a.x > bgCanvas.width) a.vx *= -1;
        if (a.y < 0 || a.y > bgCanvas.height) a.vy *= -1;

        ctx.fillStyle = 'rgba(139, 92, 246, 0.72)';
        ctx.beginPath();
        ctx.arc(a.x, a.y, 1.8, 0, Math.PI * 2);
        ctx.fill();

        for (let j = i + 1; j < nodes.length; j++) {
          const b = nodes[j];
          const dist = Math.hypot(a.x - b.x, a.y - b.y);
          if (dist < 145) {
            ctx.strokeStyle = `rgba(56, 189, 248, ${(1 - dist / 145) * 0.25})`;
            ctx.lineWidth = 1;
            ctx.beginPath();
            ctx.moveTo(a.x, a.y);
            ctx.lineTo(b.x, b.y);
            ctx.stroke();
          }
        }
      }
      rafId = requestAnimationFrame(drawNeural);
    };

    initNodes();
    window.addEventListener('resize', initNodes, { passive: true });
    drawNeural();
  }

  // 5. Animated Hero Performance Graph (Chart.js — Illustrative Sample Preview)
  const heroChartEl = document.getElementById('heroLandingChart');
  if (heroChartEl && window.Chart) {
    const ctx = heroChartEl.getContext('2d');
    const areaGrad = ctx.createLinearGradient(0, 0, 0, 140);
    areaGrad.addColorStop(0, 'rgba(56, 189, 248, 0.36)');
    areaGrad.addColorStop(1, 'rgba(139, 92, 246, 0.0)');

    new Chart(heroChartEl, {
      type: 'line',
      data: {
        labels: ['Wk 1', 'Wk 2', 'Wk 3', 'Wk 4', 'Wk 5', 'Wk 6'],
        datasets: [
          {
            label: 'Sample Score (%)',
            data: [54, 62, 69, 76, 82, 88],
            borderColor: '#38bdf8',
            backgroundColor: areaGrad,
            borderWidth: 2.5,
            tension: 0.4,
            fill: true,
            pointRadius: 3.5,
            pointBackgroundColor: '#ffffff',
            pointBorderColor: '#38bdf8',
            pointBorderWidth: 2
          },
          {
            label: 'Sample Accuracy (%)',
            data: [50, 58, 65, 72, 79, 85],
            borderColor: '#a855f7',
            backgroundColor: 'transparent',
            borderWidth: 2,
            borderDash: [5, 5],
            tension: 0.4,
            pointRadius: 3,
            pointBackgroundColor: '#a855f7'
          }
        ]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: prefersReduced ? false : { duration: 1200 },
        scales: {
          x: {
            grid: { display: false },
            ticks: { color: '#94a3b8', font: { size: 11 } }
          },
          y: {
            min: 40,
            max: 100,
            grid: { color: 'rgba(148, 163, 184, 0.1)' },
            ticks: { color: '#94a3b8', font: { size: 11 }, callback: (v) => v + '%' }
          }
        },
        plugins: {
          legend: {
            position: 'top',
            align: 'end',
            labels: { color: '#cbd5e1', boxWidth: 8, usePointStyle: true, font: { size: 11 } }
          }
        }
      }
    });
  }

  // 6. Interactive 7-Step Adaptive Learning Workflow
  const stepCards = document.querySelectorAll('.fut-step-card');
  const stepCaption = document.getElementById('workflowDetailText');
  if (stepCards.length && stepCaption) {
    let current = 0;
    let timer = null;

    const selectStep = (idx) => {
      stepCards.forEach((c, i) => c.classList.toggle('active', i === idx));
      if (stepCards[idx]) {
        stepCaption.textContent = stepCards[idx].dataset.detail || '';
      }
      current = idx;
    };

    stepCards.forEach((card, idx) => {
      card.addEventListener('click', () => {
        if (timer) clearInterval(timer);
        selectStep(idx);
      });
    });

    if (!prefersReduced) {
      timer = setInterval(() => {
        selectStep((current + 1) % stepCards.length);
      }, 3600);
    }
  }
});
