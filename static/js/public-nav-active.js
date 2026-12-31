(function () {
    function normalizePath(path) {
        return path === '/' ? path : path.replace(/\/+$/, '') + '/';
    }

    function activateCurrentNavigation() {
        var currentPath = normalizePath(window.location.pathname);

        document.querySelectorAll('body.public-site-page nav, body.site-page-background nav').forEach(function (nav) {
            var bestLink = null;
            var bestPathLength = -1;

            nav.querySelectorAll('a[href]').forEach(function (link) {
                link.classList.remove('active');
                link.removeAttribute('aria-current');

                var href = link.getAttribute('href');
                if (!href || href.charAt(0) === '#') {
                    return;
                }

                var target = new URL(href, window.location.href);

                if (target.origin !== window.location.origin) {
                    return;
                }

                var targetPath = normalizePath(target.pathname);
                var isCurrentPath = targetPath === currentPath;
                var isCurrentSection = targetPath !== '/' && currentPath.indexOf(targetPath) === 0;
                if ((isCurrentPath || isCurrentSection) && targetPath.length > bestPathLength) {
                    bestLink = link;
                    bestPathLength = targetPath.length;
                }
            });

            if (!bestLink) {
                return;
            }

            bestLink.classList.add('active');
            bestLink.setAttribute('aria-current', 'page');

            var dropdown = bestLink.closest('.dropdown');
            if (dropdown) {
                var toggle = dropdown.querySelector('.dropdown-toggle');
                if (toggle) {
                    toggle.classList.add('active');
                }
            }
        });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', activateCurrentNavigation);
    } else {
        activateCurrentNavigation();
    }
})();