import React, { useState, useEffect } from 'react'; 
import { BrowserRouter, Routes, Route, Navigate, useParams } from 'react-router-dom';
import axios from 'axios';
import API_BASE_URL from './config';
import UserProfile from './pages/UserProfile';

// --- IMPORT PAGES ---
import Home from './pages/Home';
import Login from './pages/login';      
import Register from './pages/Register';
import Dashboard from './pages/dashboard'; 
import PaymentSuccess from './pages/PaymentSuccess';
import Pricing from './pages/Pricing';
import Courses from './pages/Courses';
import AdminDashboard from './pages/AdminDashboard';
import Contact from './pages/Contact';
import ForgotPassword from './pages/ForgotPassword';
import ResetPassword from './pages/ResetPassword';
import Certificate from './pages/Certificate';
import Verify from './pages/Verify';
import SampleLesson from './pages/SampleLesson';
import SampleCertificate from './pages/SampleCertificate';
import PrivacyPolicy from './pages/PrivacyPolicy';
import TermsOfUse from './pages/TermsOfUse';     
import RefundPolicy from './pages/RefundPolicy';
import CourseView from './pages/CourseView'; 
import Resume from './pages/Resume';
import AccountSetup from './pages/AccountSetup';
import Maintenance from './pages/Maintenance';
import Blog from './pages/Blog';
import BlogPost from './pages/BlogPost';
import Resources from './pages/Resources';
import ResourcePage from './pages/ResourcePage';
import Newsletter from './pages/Newsletter';
import CookieConsent from './components/CookieConsent';
import AnnouncementBanner from './components/AnnouncementBanner';
import PWAInstallPrompt from './components/PWAInstallPrompt';

// --- IMPORT COMPONENTS ---
import ChatWidget from './components/ChatWidget';
import ScrollToTop from './components/ScrollToTop';
import RouteTracker from './components/RouteTracker';
import RouteSeo from './components/Seo';  

// --- 1. Protection Wrapper ---
const ProtectedRoute = ({ children }) => {
  const token = localStorage.getItem('token');
  if (!token) {
    return <Navigate to="/login" replace />;
  }
  return children;
};

// --- 1b. Legacy /course/:id -> /courses/:id redirect ---
// Navigate's `to` prop needs the actual resolved path, not a route pattern -
// ":id" as a literal string doesn't get substituted with the real param.
const CourseIdRedirect = () => {
  const { id } = useParams();
  return <Navigate to={`/courses/${id}`} replace />;
};

// --- 1c. Home: people who are already logged in go straight to their dashboard ---
// Decided before anything is drawn, so the home page never appears for a moment first.
const HomeRoute = () => {
  if (localStorage.getItem('token')) {
    return <Navigate to={localStorage.getItem('user_role') === 'admin' ? '/admin' : '/dashboard'} replace />;
  }
  return <Home />;
};

// --- 2. Admin Protection Wrapper ---
const AdminRoute = ({ children }) => {
  const role = localStorage.getItem('user_role');
  if (role !== 'admin') {
    return <Navigate to="/dashboard" replace />;
  }
  return children;
};


function App() {
  // =====================================================
  // 1. MAINTENANCE MODE LOGIC
  // =====================================================
  // Non-blocking: render the app immediately and apply the maintenance screen when the
  // settings arrive. The last known value is cached so repeat visits never flash.
  const cached = (() => {
    try { return JSON.parse(localStorage.getItem('ach_maintenance') || 'null'); } catch (e) { return null; }
  })();
  const [isMaintenance, setIsMaintenance] = useState(!!(cached && cached.maintenance));
  const [maintenanceUntil, setMaintenanceUntil] = useState((cached && cached.until) || null);
  const userRole = localStorage.getItem('user_role');

  useEffect(() => {
    axios.get(`${API_BASE_URL}/api/settings`, { timeout: 8000 })
      .then(res => {
        setIsMaintenance(!!res.data.maintenance);
        setMaintenanceUntil(res.data.maintenance_until || null);
        try {
          localStorage.setItem('ach_maintenance', JSON.stringify({
            maintenance: !!res.data.maintenance,
            until: res.data.maintenance_until || null,
          }));
        } catch (e) { /* ignore */ }
      })
      .catch((e) => {
        console.error("Maintenance check failed:", e);
      });
  }, []);

  // 3. BLOCK ACCESS IF MAINTENANCE IS ON (And user is not Admin)
  // We allow access to '/login' so Admins can get in to turn it off.
  if (isMaintenance && userRole !== 'admin' && !window.location.pathname.includes('/login')) {
     return <Maintenance until={maintenanceUntil} />;
  }
  // =====================================================

  return (
    <BrowserRouter>
      <ScrollToTop />
      <RouteSeo />
      <RouteTracker />

      {/* --- New-courses announcement strip --- */}
      <AnnouncementBanner />

      {/* --- GDPR Cookie Consent Banner --- */}
      {/* Note: GA4 and Meta Pixel now load unconditionally from index.html,
          so this banner no longer gates tracking scripts. */}
      <CookieConsent />
      
      <Routes>
        {/* --- Public Routes --- */}
        <Route path="/" element={<HomeRoute />} />
        <Route path="/login" element={<Login />} />
        <Route path="/signup" element={<Register />} />
        <Route path="/register" element={<Register />} />
        <Route path="/pricing" element={<Pricing />} />
        <Route path="/courses" element={<Courses />} />
        <Route path="/contact" element={<Contact />} />
        <Route path="/blog" element={<Blog />} />
        <Route path="/blog/:slug" element={<BlogPost />} />
        <Route path="/resources" element={<Resources />} />
        <Route path="/resources/:slug" element={<ResourcePage />} />
        <Route path="/newsletter" element={<Newsletter />} />
        <Route path="/forgot-password" element={<ForgotPassword />} />
        <Route path="/reset-password" element={<ResetPassword />} />
        <Route path="/privacy" element={<PrivacyPolicy />} />
        <Route path="/terms" element={<TermsOfUse />} />
        <Route path="/refund-policy" element={<RefundPolicy />} />
        <Route path="/verify/:certId" element={<Verify />} />
        <Route path="/resume" element={<Resume />} />
        <Route
          path="/setup-account"
          element={
            <ProtectedRoute>
              <AccountSetup />
            </ProtectedRoute>
          }
        />
        <Route path="/profile" element={<ProtectedRoute><UserProfile /></ProtectedRoute>} />
        
        {/* --- Course View (Public/Private logic handled inside) --- */}
        <Route path="/courses/:id" element={<CourseView />} />
        <Route path="/courses/:id/sample" element={<SampleLesson />} />
        <Route path="/sample-certificate" element={<SampleCertificate />} />
        <Route path="/course/:id" element={<CourseIdRedirect />} />

        {/* --- Protected Routes --- */}
        <Route 
          path="/dashboard" 
          element={
            <ProtectedRoute>
              <Dashboard />
            </ProtectedRoute>
          } 
        />
        
        {/* Not wrapped in ProtectedRoute: guests arrive here with no token yet -
            verify-payment (called inside PaymentSuccess) is what gives them one. */}
        <Route path="/payment-success" element={<PaymentSuccess />} />

        <Route 
          path="/certificate/:courseId" 
          element={
            <ProtectedRoute>
              <Certificate />
            </ProtectedRoute>
          } 
        />

        {/* --- Admin Routes --- */}
        <Route 
          path="/admin" 
          element={
            <ProtectedRoute>
              <AdminRoute>
                <AdminDashboard />
              </AdminRoute>
            </ProtectedRoute>
          } 
        />

        {/* Catch-all */}
        <Route path="*" element={<Navigate to="/" />} />
      </Routes>
      <ChatWidget />
      <PWAInstallPrompt />
    </BrowserRouter>
  );
}

export default App;