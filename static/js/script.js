// Global Shell Interactions: Alerts, Desktop Sidebar Collapse & Mobile Drawer
document.addEventListener('DOMContentLoaded', () => {
    // 1. Auto-dismiss flash alerts after 6 seconds
    const alerts = document.querySelectorAll('.alert-dismissible');
    alerts.forEach(alert => {
        setTimeout(() => {
            if (window.bootstrap) {
                const bsAlert = bootstrap.Alert.getOrCreateInstance(alert);
                if (bsAlert) bsAlert.close();
            }
        }, 6000);
    });

    // 2. Desktop Collapsible Sidebar (persisted in localStorage)
    const collapseBtn = document.getElementById('sidebarCollapseBtn');
    const savedCollapsed = localStorage.getItem('pl_sidebar_collapsed') === 'true';
    if (savedCollapsed && window.innerWidth >= 992) {
        document.body.classList.add('sidebar-collapsed');
    }

    if (collapseBtn) {
        collapseBtn.addEventListener('click', () => {
            document.body.classList.toggle('sidebar-collapsed');
            localStorage.setItem(
                'pl_sidebar_collapsed',
                document.body.classList.contains('sidebar-collapsed') ? 'true' : 'false'
            );
        });
    }

    // 3. Mobile Off-Canvas Sidebar Drawer
    const mobileOpenBtn = document.getElementById('mobileDrawerOpenBtn');
    const mobileCloseBtn = document.getElementById('mobileDrawerCloseBtn');
    const backdrop = document.getElementById('sidebarBackdrop');

    const closeDrawer = () => {
        document.body.classList.remove('sidebar-mobile-open');
        if (backdrop) backdrop.classList.remove('show');
    };

    if (mobileOpenBtn) {
        mobileOpenBtn.addEventListener('click', () => {
            document.body.classList.add('sidebar-mobile-open');
            if (backdrop) backdrop.classList.add('show');
        });
    }

    if (mobileCloseBtn) mobileCloseBtn.addEventListener('click', closeDrawer);
    if (backdrop) backdrop.addEventListener('click', closeDrawer);

    // 4. Password Visibility Toggle Helper (used on Login & Register)
    document.querySelectorAll('[data-toggle-password]').forEach(btn => {
        btn.addEventListener('click', () => {
            const targetId = btn.getAttribute('data-toggle-password');
            const input = document.getElementById(targetId);
            if (!input) return;
            const isHidden = input.type === 'password';
            input.type = isHidden ? 'text' : 'password';
            const icon = btn.querySelector('i');
            if (icon) {
                icon.className = isHidden ? 'bi bi-eye-slash-fill' : 'bi bi-eye-fill';
            }
        });
    });
});
