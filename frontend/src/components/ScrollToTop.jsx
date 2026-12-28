import { useEffect, useRef } from 'react';
import { useLocation } from 'react-router-dom';

const ScrollToTop = () => {
  const { pathname } = useLocation();

  const lastPath = useRef(pathname);

  useEffect(() => {
    // Not on the first load: the visitor may already be scrolling the saved page React takes over from
    if (lastPath.current === pathname) return;
    lastPath.current = pathname;
    // Instantly jump to the top of the page when the route (URL) changes
    window.scrollTo(0, 0);
  }, [pathname]);

  return null;
};

export default ScrollToTop;