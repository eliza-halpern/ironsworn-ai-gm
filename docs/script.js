/* ═══════════════════════════════════════════════════════════
   Ironsworn AI — Portfolio Interactions
   ═══════════════════════════════════════════════════════════ */

// ─── Scroll-triggered fade-in animations ───
document.addEventListener('DOMContentLoaded', () => {

    // Add fade-in class to elements
    const animTargets = [
        '.section-header', '.section-intro', '.lead',
        '.overview-main', '.challenge-card',
        '.arch-node', '.principle',
        '.pipeline-stage', '.tom-card',
        '.graph-visual', '.graph-detail-card', '.state-schema',
        '.feature-card',
        '.tech-category',
        '.code-tabs', '.code-panels',
        '.file-tree',
        '.overview-sidebar',
        '.tom-section h3', '.tom-intro',
        '.hero-stats', '.hero-cta'
    ];

    animTargets.forEach(sel => {
        document.querySelectorAll(sel).forEach((el, i) => {
            el.classList.add('fade-in');
            el.style.transitionDelay = `${i * 60}ms`;
        });
    });

    const observer = new IntersectionObserver((entries) => {
        entries.forEach(entry => {
            if (entry.isIntersecting) {
                entry.target.classList.add('visible');
            }
        });
    }, { threshold: 0.08, rootMargin: '0px 0px -40px 0px' });

    document.querySelectorAll('.fade-in').forEach(el => observer.observe(el));


    // ─── Code tabs ───
    const tabs = document.querySelectorAll('.code-tab');
    const panels = document.querySelectorAll('.code-panel');

    tabs.forEach(tab => {
        tab.addEventListener('click', () => {
            const target = tab.dataset.tab;

            tabs.forEach(t => t.classList.remove('active'));
            panels.forEach(p => p.classList.remove('active'));

            tab.classList.add('active');
            document.getElementById(`panel-${target}`).classList.add('active');
        });
    });


    // ─── Navbar scroll effect ───
    const navbar = document.getElementById('navbar');
    let lastScroll = 0;

    window.addEventListener('scroll', () => {
        const currentScroll = window.pageYOffset;

        if (currentScroll > 100) {
            navbar.style.background = 'rgba(10, 10, 15, 0.95)';
        } else {
            navbar.style.background = 'rgba(10, 10, 15, 0.85)';
        }

        lastScroll = currentScroll;
    }, { passive: true });


    // ─── Active nav link highlighting ───
    const sections = document.querySelectorAll('section[id]');
    const navLinks = document.querySelectorAll('.nav-links a');

    const highlightNav = () => {
        const scrollPos = window.scrollY + 120;

        sections.forEach(section => {
            const top = section.offsetTop;
            const height = section.offsetHeight;
            const id = section.getAttribute('id');

            if (scrollPos >= top && scrollPos < top + height) {
                navLinks.forEach(link => {
                    link.style.color = '';
                    if (link.getAttribute('href') === `#${id}`) {
                        link.style.color = '#e8e6f0';
                    }
                });
            }
        });
    };

    window.addEventListener('scroll', highlightNav, { passive: true });
    highlightNav();


    // ─── Mobile nav toggle ───
    const toggle = document.querySelector('.nav-toggle');
    const navLinksContainer = document.querySelector('.nav-links');

    if (toggle) {
        toggle.addEventListener('click', () => {
            const isOpen = navLinksContainer.style.display === 'flex';
            navLinksContainer.style.display = isOpen ? 'none' : 'flex';
            navLinksContainer.style.flexDirection = 'column';
            navLinksContainer.style.position = 'absolute';
            navLinksContainer.style.top = '64px';
            navLinksContainer.style.right = '24px';
            navLinksContainer.style.background = 'rgba(10, 10, 15, 0.98)';
            navLinksContainer.style.padding = '16px 24px';
            navLinksContainer.style.borderRadius = '8px';
            navLinksContainer.style.border = '1px solid rgba(255,255,255,0.06)';
            navLinksContainer.style.gap = '12px';
        });
    }


    // ─── Smooth scroll for anchor links ───
    document.querySelectorAll('a[href^="#"]').forEach(anchor => {
        anchor.addEventListener('click', (e) => {
            e.preventDefault();
            const target = document.querySelector(anchor.getAttribute('href'));
            if (target) {
                const offset = 80;
                const top = target.getBoundingClientRect().top + window.pageYOffset - offset;
                window.scrollTo({ top, behavior: 'smooth' });

                // Close mobile nav if open
                if (window.innerWidth <= 768) {
                    navLinksContainer.style.display = 'none';
                }
            }
        });
    });


    // ─── Stat counter animation ───
    const statNumbers = document.querySelectorAll('.stat-number');

    const animateCounter = (el) => {
        const text = el.textContent;
        const match = text.match(/^([\d,]+)(\+?)$/);
        if (!match) return;

        const target = parseInt(match[1].replace(/,/g, ''), 10);
        const suffix = match[2] || '';
        const duration = 1200;
        const start = performance.now();

        const step = (now) => {
            const elapsed = now - start;
            const progress = Math.min(elapsed / duration, 1);
            const eased = 1 - Math.pow(1 - progress, 3); // ease-out cubic
            const current = Math.round(eased * target);

            el.textContent = current.toLocaleString() + suffix;

            if (progress < 1) {
                requestAnimationFrame(step);
            }
        };

        requestAnimationFrame(step);
    };

    const counterObserver = new IntersectionObserver((entries) => {
        entries.forEach(entry => {
            if (entry.isIntersecting) {
                animateCounter(entry.target);
                counterObserver.unobserve(entry.target);
            }
        });
    }, { threshold: 0.5 });

    statNumbers.forEach(el => counterObserver.observe(el));
});
