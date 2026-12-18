// Landing Page Interactive 3D & Motion Script (Design A: Premium 3D AI SaaS)
document.addEventListener('DOMContentLoaded', () => {
  // 1. Sticky Navbar Scroll State
  const navbar = document.getElementById('landingNavbar');
  if (navbar) {
    const onScroll = () => {
      if (window.scrollY > 24) {
        navbar.classList.add('scrolled');
      } else {
        navbar.classList.remove('scrolled');
      }
    };
    window.addEventListener('scroll', onScroll, { passive: true });
    onScroll();
  }

  // 2. Smooth Scroll Reveal Animations
  const revealEls = document.querySelectorAll('.reveal-up');
  if ('IntersectionObserver' in window) {
    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.add('visible');
            observer.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.12 }
    );
    revealEls.forEach((el) => observer.observe(el));
  } else {
    revealEls.forEach((el) => el.classList.add('visible'));
  }

  // 3. Subtle 3D Mouse Tilt on Hero Dashboard Mockup (Desktop)
  const scene = document.querySelector('.la-scene-3d');
  const heroCard = document.querySelector('.la-hero-card-3d');
  if (scene && heroCard && window.matchMedia('(min-width: 992px)').matches) {
    scene.addEventListener('mousemove', (e) => {
      const rect = scene.getBoundingClientRect();
      const x = (e.clientX - rect.left) / rect.width - 0.5;
      const y = (e.clientY - rect.top) / rect.height - 0.5;
      const rotY = -8 + x * 10;
      const rotX = 4 - y * 8;
      heroCard.style.transform = `rotateY(${rotY.toFixed(2)}deg) rotateX(${rotX.toFixed(2)}deg)`;
    });
    scene.addEventListener('mouseleave', () => {
      heroCard.style.transform = 'rotateY(-8deg) rotateX(4deg)';
    });
  }

  // 4. Animated Hero Performance Chart (Chart.js)
  const heroCanvas = document.getElementById('heroLandingChart');
  if (heroCanvas && window.Chart) {
    const ctx = heroCanvas.getContext('2d');
    const grad = ctx.createLinearGradient(0, 0, 0, 140);
    grad.addColorStop(0, 'rgba(56, 189, 248, 0.38)');
    grad.addColorStop(1, 'rgba(124, 58, 237, 0.0)');

    new Chart(heroCanvas, {
      type: 'line',
      data: {
        labels: ['Wk 1', 'Wk 2', 'Wk 3', 'Wk 4', 'Wk 5', 'Wk 6'],
        datasets: [
          {
            label: 'Mastery Score (%)',
            data: [54, 62, 69, 76, 82, 89],
            borderColor: '#38bdf8',
            backgroundColor: grad,
            borderWidth: 3,
            tension: 0.42,
            fill: true,
            pointRadius: 4,
            pointBackgroundColor: '#ffffff',
            pointBorderColor: '#38bdf8',
            pointBorderWidth: 2
          },
          {
            label: 'Quiz Accuracy (%)',
            data: [50, 58, 66, 73, 79, 86],
            borderColor: '#a855f7',
            backgroundColor: 'transparent',
            borderWidth: 2,
            borderDash: [5, 5],
            tension: 0.42,
            pointRadius: 3,
            pointBackgroundColor: '#c084fc'
          }
        ]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: { duration: 1400 },
        scales: {
          x: {
            grid: { display: false },
            ticks: { color: '#94a3b8', font: { size: 11 } }
          },
          y: {
            min: 40,
            max: 100,
            grid: { color: 'rgba(255, 255, 255, 0.08)' },
            ticks: { color: '#94a3b8', font: { size: 11 }, callback: (v) => v + '%' }
          }
        },
        plugins: {
          legend: {
            position: 'top',
            align: 'end',
            labels: { color: '#e2e8f0', boxWidth: 8, usePointStyle: true, font: { size: 11 } }
          }
        }
      }
    });
  }

  // 5. Interactive 7-Step Adaptive Learning Workflow
  const stepCards = document.querySelectorAll('.la-step-card');
  const stepCaption = document.getElementById('workflowDetailText');
  if (stepCards.length && stepCaption) {
    let activeIdx = 0;
    let autoTimer = null;

    const activateStep = (idx) => {
      stepCards.forEach((c, i) => {
        c.classList.toggle('active', i === idx);
      });
      const target = stepCards[idx];
      if (target) {
        stepCaption.textContent = target.dataset.detail || '';
      }
      activeIdx = idx;
    };

    stepCards.forEach((card, idx) => {
      card.addEventListener('click', () => {
        if (autoTimer) clearInterval(autoTimer);
        activateStep(idx);
      });
    });

    autoTimer = setInterval(() => {
      activateStep((activeIdx + 1) % stepCards.length);
    }, 3400);
  }
});
