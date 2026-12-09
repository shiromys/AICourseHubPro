import React, { useState, useRef, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import axios from 'axios';
import API_BASE_URL from '../config'; 
import { 
  XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, AreaChart, Area,
  LineChart, Line
} from 'recharts';
import { 
  LayoutDashboard, BookOpen, DollarSign, Users, Mail, Activity, Plus, 
  Edit, Search, Settings, FileText, LogOut, Eye, X, Save, Archive, Upload,
  Trash2, RefreshCcw, ShieldAlert, AlertTriangle, Shield, ShieldCheck, CheckCircle,
  CheckSquare, HelpCircle, Bell, ChevronDown, User as UserIcon, Ban, Menu, FileJson,
  TrendingUp, TrendingDown, AlertCircle, KeyRound, Unlock, Award, Fingerprint, Download as DownloadIcon, ClipboardCheck
} from 'lucide-react';
import FootprintModal from '../components/admin/FootprintModal';
import CertificatesPanel from '../components/admin/CertificatesPanel';
import NewsletterPanel from '../components/admin/NewsletterPanel';
import CourseUpgradePanel from '../components/admin/CourseUpgradePanel';
import AuditLogsPanel from '../components/admin/AuditLogsPanel';
import FlaggedPaymentsPanel from '../components/admin/FlaggedPaymentsPanel';
import RevenuePanel from '../components/admin/RevenuePanel';
import ResourcesPanel from '../components/admin/ResourcesPanel';
import ContentPanel from '../components/admin/ContentPanel';
import NexusPanel from '../components/admin/NexusPanel';
import AdminSearch, { useDebounced } from '../components/admin/AdminSearch';
import MaintenanceModal, { tzName } from '../components/admin/MaintenanceModal';

// --- MOCK DATA ---
const MOCK_REVENUE_DATA = [
  { name: 'Jan', revenue: 0 }, { name: 'Feb', revenue: 0 },
  { name: 'Mar', revenue: 0 }, { name: 'Apr', revenue: 0 },
  { name: 'May', revenue: 0 }, { name: 'Jun', revenue: 0 },
  { name: 'Jul', revenue: 0 },
];

// --- SIDEBAR ITEM COMPONENT ---
const SidebarItem = ({ id, icon: Icon, label, activeTab, setActiveTab, closeMobileMenu }) => (
  <button 
    onClick={() => { setActiveTab(id); if (closeMobileMenu) closeMobileMenu(); }} 
    className={`w-full flex items-center gap-3 px-4 py-3 rounded-lg transition-all mb-1 font-medium ${
      activeTab === id 
      ? 'bg-red-600 text-white shadow-md shadow-red-200' 
      : 'text-gray-600 hover:bg-gray-100 hover:text-red-600'
    }`}
  >
    <Icon size={18} /> <span className="text-sm">{label}</span>
  </button>
);

// Links from the Application Nexus open the admin on a given tab (and search), e.g. /admin?tab=users&q=ann@example.com
const DEEP_LINK_TABS = ['users', 'deleted_users', 'nexus'];
const deepLink = () => {
  try {
    const p = new URLSearchParams(window.location.search);
    return { tab: DEEP_LINK_TABS.includes(p.get('tab')) ? p.get('tab') : null, q: (p.get('q') || '').slice(0, 100) };
  } catch { return { tab: null, q: '' }; }
};

const AdminDashboard = () => {
  const navigate = useNavigate();
  const fileInputRef = useRef(null); 
  const [activeTab, setActiveTab] = useState(() => deepLink().tab || 'overview'); 
  const [isSidebarOpen, setIsSidebarOpen] = useState(false);

  // --- DATA STATES ---
  const [adminName, setAdminName] = useState("Admin User");
  const [adminInitials, setAdminInitials] = useState("AD");
  const [courses, setCourses] = useState([]); 
  const [users, setUsers] = useState([]); 
  const [stats, setStats] = useState({ revenue: 0, students: 0, courses: 0, uptime: "99.9%", chart_data: [], recent_messages: [] });
  const [headerDb, setHeaderDb] = useState(null);       // null = checking, true/false = real database status
  const [analyticsDays, setAnalyticsDays] = useState(30);
  const [grantAmount, setGrantAmount] = useState('');
  const [resetConfirm, setResetConfirm] = useState('');
  const [messages, setMessages] = useState([]);
  const [userSearch, setUserSearch] = useState(() => (['users', 'deleted_users'].includes(deepLink().tab) ? deepLink().q : ''));
  const [userTotal, setUserTotal] = useState(0);
  const [supportSearch, setSupportSearch] = useState('');
  const [courseSearch, setCourseSearch] = useState('');
  const userQ = useDebounced(userSearch.trim());
  const supportQ = useDebounced(supportSearch.trim());
  const listReq = useRef(0);
  const USER_LIMIT = 100;
  const [logs, setLogs] = useState([]);
  const [settings, setSettings] = useState({ maintenance: false, maintenance_until: null, registrations: true });
  const [maintModal, setMaintModal] = useState(null);   // null | 'on' | 'edit'
  const [maintBusy, setMaintBusy] = useState(false);
  const [maintError, setMaintError] = useState('');
  const [analytics, setAnalytics] = useState(null);
  const [resetDate, setResetDate] = useState('');
  const [resetLoading, setResetLoading] = useState(false);
  const [systemHealth, setSystemHealth] = useState(null);
  const [loading, setLoading] = useState(false);

  // --- UI STATES ---
  const [showNotifications, setShowNotifications] = useState(false);
  const [showProfileMenu, setShowProfileMenu] = useState(false);
  
  // --- MODAL STATES ---
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [newCourse, setNewCourse] = useState({ title: '', description: '', price: 29, category: 'HR', modules: [] });
  const [isEditModalOpen, setIsEditModalOpen] = useState(false);
  const [editingCourse, setEditingCourse] = useState(null);
  const [isBanModalOpen, setIsBanModalOpen] = useState(false);
  const [selectedUser, setSelectedUser] = useState(null);
  const [footprintUserId, setFootprintUserId] = useState(null);
  const [uploadedCurriculum, setUploadedCurriculum] = useState(null); // {modules, lessons, filename} when edit-mode JSON was loaded
  const [learnerMode, setLearnerMode] = useState('clamp');          // 'clamp' | 'reset' for in-progress learners
  const [banDuration, setBanDuration] = useState(30);
  const [isGrantAccessModalOpen, setIsGrantAccessModalOpen] = useState(false);
  const [grantAccessCourseId, setGrantAccessCourseId] = useState('');
  const [isCloseTicketModalOpen, setIsCloseTicketModalOpen] = useState(false);
  const [messageToClose, setMessageToClose] = useState(null);

  // Users and support messages are searched on the server, so the list stays fast with many records.
  const refreshUsers = async (type = 'active') => {
    const t = localStorage.getItem('token'); if (!t) return;
    const id = ++listReq.current;
    try {
      const r = await axios.get(`${API_BASE_URL}/api/users`, { params: { type, q: userQ || undefined, limit: USER_LIMIT, paged: 1 }, headers: { Authorization: `Bearer ${t}` } });
      if (id !== listReq.current) return;           // a newer search has already replaced this one
      setUsers(r.data.items); setUserTotal(r.data.total);
    } catch (e) { console.error('Fetch Error:', e); }
  };
  const loadMessages = async () => {
    const t = localStorage.getItem('token'); if (!t) return;
    const id = ++listReq.current;
    try {
      const r = await axios.get(`${API_BASE_URL}/api/admin/messages`, { params: { q: supportQ || undefined }, headers: { Authorization: `Bearer ${t}` } });
      if (id !== listReq.current) return;
      setMessages(r.data);
    } catch (e) { console.error('Fetch Error:', e); }
  };
  const lastTab = useRef(activeTab);   // only clear the searches when the tab really changes (keeps a deep-link search)
  useEffect(() => { if (lastTab.current === activeTab) return; lastTab.current = activeTab; setUserSearch(''); setSupportSearch(''); }, [activeTab]);
  useEffect(() => {
    if (activeTab === 'users') refreshUsers('active');
    else if (activeTab === 'deleted_users') refreshUsers('deleted');
    else if (activeTab === 'support') loadMessages();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTab, userQ, supportQ]);

  // --- FETCH DATA ---
  useEffect(() => {
    const token = localStorage.getItem('token');
    const storedName = localStorage.getItem('user_name');

    if(token) {
      if (storedName) {
          setAdminName(storedName);
          const parts = storedName.trim().split(' ');
          let initials = parts[0][0];
          if (parts.length > 1) { initials += parts[parts.length - 1][0]; }
          setAdminInitials(initials.toUpperCase());
      }

      setLoading(true);
      fetchCourses(token); 
      
      const loadTabData = async () => {
        try {
            if (activeTab === 'overview') { 
              const s = await axios.get(`${API_BASE_URL}/api/admin/stats`, { headers: { Authorization: `Bearer ${token}` } });
              setStats(s.data);
              const u = await axios.get(`${API_BASE_URL}/api/users?type=active`, { headers: { Authorization: `Bearer ${token}` } });
              setUsers(u.data);
            }
            else if (activeTab === 'courses') { 
              const r = await axios.get(`${API_BASE_URL}/api/courses`, { headers: { Authorization: `Bearer ${token}` } });
              setCourses(r.data);
            }
            else if (activeTab === 'settings') { 
              const r = await axios.get(`${API_BASE_URL}/api/settings`); 
              setSettings(r.data); 
            }
            else if (activeTab === 'analytics') {
              const r = await axios.get(`${API_BASE_URL}/api/admin/analytics`, { params: { days: analyticsDays }, headers: { Authorization: `Bearer ${token}` } });
              setAnalytics(r.data);
            }
            else if (activeTab === 'system') {
              const r = await axios.get(`${API_BASE_URL}/api/admin/system-health`, { headers: { Authorization: `Bearer ${token}` } });
              setSystemHealth(r.data);
            }
        } catch(e) { console.error("Fetch Error:", e); }
        setLoading(false);
      };
      loadTabData();
      axios.get(`${API_BASE_URL}/api/admin/system-health`, { headers: { Authorization: `Bearer ${token}` } })
        .then(r => setHeaderDb(!!r.data.db_connected)).catch(() => setHeaderDb(false));
    } else {
        navigate('/login');
    }
  }, [activeTab, navigate, analyticsDays]);

  // Seed the chart when systemHealth first loads
  useEffect(() => {
    if (systemHealth && systemHealth.cpu_percent !== undefined) {
      setServerLoadHistory(prev => {
        // Only seed if all zeros (first load)
        if (prev.every(p => p.load === 0)) {
          return prev.map((p, i) => ({ ...p, load: i === 19 ? systemHealth.cpu_percent : 0 }));
        }
        return prev;
      });
    }
  }, [systemHealth]);
  const [serverLoadHistory, setServerLoadHistory] = useState(
    [...Array(20)].map((_, i) => ({ time: i, load: 0 }))
  );
  useEffect(() => {
    if (activeTab !== 'system') return;
    const token = localStorage.getItem('token');
    const refresh = async () => {
      try {
        const r = await axios.get(`${API_BASE_URL}/api/admin/system-health`, { headers: { Authorization: `Bearer ${token}` } });
        setSystemHealth(r.data);
        setServerLoadHistory(prev => {
          const next = [...prev.slice(1), { time: Date.now(), load: r.data.cpu_percent }];
          return next;
        });
      } catch(e) { console.error("Health refresh error:", e); }
    };
    const interval = setInterval(refresh, 10000);
    return () => clearInterval(interval);
  }, [activeTab]);

  // --- API CALLS ---
  const fetchCourses = async (t) => { const r = await axios.get(`${API_BASE_URL}/api/courses`, { headers: { Authorization: `Bearer ${t}` } }); setCourses(r.data); };

  const handleResetTestData = async () => {
    if (!resetDate) { alert("Please select a cutoff date first."); return; }
    if (!window.confirm(`This will permanently delete all enrollments and non-admin users created before ${resetDate}. This cannot be undone. Are you sure?`)) return;
    try {
      setResetLoading(true);
      const t = localStorage.getItem('token');
      const r = await axios.delete(`${API_BASE_URL}/api/admin/reset-test-data`, {
        headers: { Authorization: `Bearer ${t}` },
        data: { cutoff_date: resetDate }
      });
      alert(`Done! Deleted ${r.data.deleted_enrollments} test enrollments and ${r.data.deleted_users} test users.`);
      setResetConfirm('');
      const s = await axios.get(`${API_BASE_URL}/api/admin/analytics`, { params: { days: analyticsDays }, headers: { Authorization: `Bearer ${t}` } });
      setAnalytics(s.data);
    } catch(e) { console.error("Reset failed:", e); alert("Failed to reset test data. Please try again."); }
    finally { setResetLoading(false); }
  };

  // --- HANDLERS ---
  const toggleSetting = async (key) => {
    const newValue = !settings[key];
    setSettings(prev => ({ ...prev, [key]: newValue }));
    try {
      const token = localStorage.getItem('token');
      await axios.post(`${API_BASE_URL}/api/settings`, { [key]: newValue }, { headers: { Authorization: `Bearer ${token}` } });
    } catch (error) { 
        console.error("Failed to save setting", error);
        setSettings(prev => ({ ...prev, [key]: !newValue })); 
        alert("Failed to update setting. Check if Backend is running properly."); 
    }
  };

  // Maintenance mode: turning it ON always asks first (and when it should end); turning it OFF is immediate.
  const saveMaintenance = async (payload) => {
    setMaintBusy(true); setMaintError('');
    try {
      const token = localStorage.getItem('token');
      const r = await axios.post(`${API_BASE_URL}/api/settings`, payload, { headers: { Authorization: `Bearer ${token}` } });
      setSettings(prev => ({ ...prev, maintenance: !!r.data.maintenance, maintenance_until: r.data.maintenance_until || null }));
      setMaintModal(null);
    } catch (e) { setMaintError(e.response?.data?.msg || 'Could not save. Please try again.'); }
    setMaintBusy(false);
  };
  const onMaintenanceToggle = () => {
    if (settings.maintenance) { saveMaintenance({ maintenance: false }); return; }
    setMaintError(''); setMaintModal('on');
  };
  const confirmMaintenance = (untilIso) => saveMaintenance(maintModal === 'edit'
    ? (untilIso ? { maintenance_until: untilIso } : { maintenance: true })
    : { maintenance: true, ...(untilIso ? { maintenance_until: untilIso } : {}) });
  // If an end time passes while this page is open, refresh the switch so it shows the truth.
  useEffect(() => {
    if (!settings.maintenance || !settings.maintenance_until) return undefined;
    const ms = new Date(settings.maintenance_until).getTime() - Date.now() + 2500;
    if (ms <= 0 || ms > 2147483000) return undefined;
    const t = setTimeout(() => { axios.get(`${API_BASE_URL}/api/settings`).then(r => setSettings(prev => ({ ...prev, ...r.data }))).catch(() => {}); }, ms);
    return () => clearTimeout(t);
  }, [settings.maintenance, settings.maintenance_until]);

  const handleToggleAdmin = async (user) => {
    if (!window.confirm(`${user.role === 'Admin' ? 'Demote' : 'Promote'} ${user.name}?`)) return;
    try {
      const t = localStorage.getItem('token');
      await axios.put(`${API_BASE_URL}/api/users/${user.id}/role`, { is_admin: user.role !== 'Admin' }, { headers: { Authorization: `Bearer ${t}` } });
      await refreshUsers('active');
    } catch (e) { console.error("Role change failed:", e); alert("Failed to update role. Please try again."); }
  };
  const openBanModal = (user) => { setSelectedUser(user); setBanDuration(30); setIsBanModalOpen(true); };
  const handleConfirmBan = async () => {
    try {
      const t = localStorage.getItem('token');
      await axios.post(`${API_BASE_URL}/api/users/${selectedUser.id}/ban`, { days: banDuration }, { headers: { Authorization: `Bearer ${t}` } });
      setIsBanModalOpen(false);
      await refreshUsers('active');
    } catch (e) { console.error("Ban failed:", e); alert("Failed to ban user. Please try again."); }
  };
  const handleUnban = async (user) => {
    try {
      const t = localStorage.getItem('token');
      await axios.post(`${API_BASE_URL}/api/users/${user.id}/ban`, { days: 0 }, { headers: { Authorization: `Bearer ${t}` } });
      await refreshUsers('active');
    } catch (e) { console.error("Unban failed:", e); alert("Failed to unban user. Please try again."); }
  };
  const handleDeleteUser = async (user) => {
    if (!window.confirm(`Delete ${user.name}? This will move them to Deleted Accounts.`)) return;
    try {
      const t = localStorage.getItem('token');
      await axios.delete(`${API_BASE_URL}/api/users/${user.id}/delete`, { headers: { Authorization: `Bearer ${t}` } });
      await refreshUsers('active');
    } catch (e) { console.error("Delete failed:", e); alert("Failed to delete user. Please try again."); }
  };
  const handleRestoreUser = async (user) => { if(!window.confirm(`Restore ${user.name}? They will regain access to their account.`)) return; try { const t=localStorage.getItem('token'); await axios.post(`${API_BASE_URL}/api/users/${user.id}/restore`, {}, { headers: { Authorization: `Bearer ${t}` } }); await refreshUsers('deleted'); } catch(e) { console.error("Restore failed:", e); alert("Failed to restore user. Please try again."); } };
  const openGrantAccessModal = (user) => { setSelectedUser(user); setGrantAccessCourseId(''); setIsGrantAccessModalOpen(true); };
  const handleConfirmGrantAccess = async () => {
    if (!grantAccessCourseId) { alert("Please select a course."); return; }
    try {
      const t = localStorage.getItem('token');
      const r = await axios.post(`${API_BASE_URL}/api/users/${selectedUser.id}/grant-course`, { course_id: grantAccessCourseId, amount: grantAmount }, { headers: { Authorization: `Bearer ${t}` } });
      alert(r.data.msg);
      setGrantAmount('');
      setIsGrantAccessModalOpen(false);
    } catch (e) { console.error("Grant access failed:", e); alert("Failed to grant access. Please try again."); }
  };
  const handleSendReset = async (user) => {
    if (!window.confirm(`Send a password reset email to ${user.name} (${user.email})?`)) return;
    try {
      const t = localStorage.getItem('token');
      const r = await axios.post(`${API_BASE_URL}/api/users/${user.id}/send-reset`, {}, { headers: { Authorization: `Bearer ${t}` } });
      alert(r.data.msg);
    } catch (e) { console.error("Send reset failed:", e); alert("Failed to send reset email. Please try again."); }
  };
  
  const handleSaveCourse = async () => {
    try {
      const t = localStorage.getItem('token');
      const r = await axios.post(`${API_BASE_URL}/api/courses`, newCourse, { headers: { Authorization: `Bearer ${t}` } });
      setCourses([...courses, r.data]);
      setIsModalOpen(false);
    } catch (e) { console.error("Save course failed:", e); alert("Failed to save course. Please try again."); }
  };
  const handleUpdateCourse = async () => {
    try {
      const t = localStorage.getItem('token');
      const res = await axios.put(`${API_BASE_URL}/api/courses/${editingCourse.id}`,
        { ...editingCourse, ...(uploadedCurriculum ? { learner_progress: learnerMode } : {}) },
        { headers: { Authorization: `Bearer ${t}` } });
      setIsEditModalOpen(false);
      if (res.data.learners || res.data.warnings) {
        const l = res.data.learners;
        alert([
          'Course updated.',
          l ? `In-progress learners ${learnerMode === 'reset' ? 'reset to the start' : 'kept in place'}: ${l.in_progress} (${l.moved} moved). Completed learners untouched: ${l.completed}.` : '',
          ...(res.data.warnings || []).map(w => 'Warning: ' + w),
        ].filter(Boolean).join('\n\n'));
      }
      setUploadedCurriculum(null);
      const r = await axios.get(`${API_BASE_URL}/api/courses`, { headers: { Authorization: `Bearer ${t}` } });
      setCourses(r.data);
    } catch (e) { console.error("Update course failed:", e); alert("Failed to update course. Please try again."); }
  };
  const handleDeleteCourse = async (id) => {
    if (!window.confirm("Archive this course? It will be hidden from students.")) return;
    try {
      const t = localStorage.getItem('token');
      await axios.delete(`${API_BASE_URL}/api/courses/${id}`, { headers: { Authorization: `Bearer ${t}` } });
      const r = await axios.get(`${API_BASE_URL}/api/courses`, { headers: { Authorization: `Bearer ${t}` } });
      setCourses(r.data);
    } catch (e) { console.error("Delete course failed:", e); alert("Failed to archive course. Please try again."); }
  };

  const initiateCloseTicket = (id) => { setMessageToClose(id); setIsCloseTicketModalOpen(true); };
  const confirmCloseTicket = async () => { const t=localStorage.getItem('token'); await axios.put(`${API_BASE_URL}/api/admin/messages/${messageToClose}/read`, {}, { headers: { Authorization: `Bearer ${t}` } }); setMessages(prev => prev.filter(msg => msg.id !== messageToClose)); setIsCloseTicketModalOpen(false); };

  const handleAddModule = (isEdit) => { const t = isEdit ? editingCourse : newCourse; const u = {...t, modules: [...t.modules, {title: "New Module", lessons: []}]}; isEdit ? setEditingCourse(u) : setNewCourse(u); };
  const handleAddLesson = (mIdx, isEdit) => { const t = isEdit ? editingCourse : newCourse; const u = [...t.modules]; u[mIdx].lessons.push({title: "New Lesson", type: "text", content: ""}); isEdit ? setEditingCourse({...t, modules: u}) : setNewCourse({...t, modules: u}); };
  const handleModuleTitleChange = (i, v, isEdit) => { const t = isEdit ? editingCourse : newCourse; const u = [...t.modules]; u[i].title = v; isEdit ? setEditingCourse({...t, modules: u}) : setNewCourse({...t, modules: u}); };
  const handleLessonTitleChange = (mIdx, lIdx, v, isEdit) => { const t = isEdit ? editingCourse : newCourse; const u = [...t.modules]; u[mIdx].lessons[lIdx].title = v; isEdit ? setEditingCourse({...t, modules: u}) : setNewCourse({...t, modules: u}); };
  
  const handleOpenModal = () => { setNewCourse({ title: '', description: '', price: 29, category: 'HR', modules: [] }); setIsModalOpen(true); };
  
  // --- JSON UPLOAD LOGIC ---
  const handleJsonUpload = (e) => { 
    const f=e.target.files[0]; 
    if(!f)return; 
    const r=new FileReader(); 
    r.onload=(ev)=>{ 
        try{
            const j=JSON.parse(ev.target.result); 
            // Handles both full course object or just modules array
            const loadedModules = Array.isArray(j) ? j : (j.modules || []);
            const loadedTitle = j.title || newCourse.title;
            const loadedDesc = j.description || newCourse.description;
            const loadedPrice = j.price || newCourse.price;
            const loadedCat = j.category || newCourse.category;

            setNewCourse({
                ...newCourse, 
                title: loadedTitle,
                description: loadedDesc,
                price: loadedPrice,
                category: loadedCat,
                modules: loadedModules
            }); 
            alert(`Loaded ${loadedModules.length} modules from JSON!`);
        } catch(err){
            alert("Invalid JSON format");
        } 
    }; 
    r.readAsText(f); 
  };

  // Edit-mode upload: replaces ONLY the curriculum (modules) and description. Title, price and
  // category stay as they are, so Stripe price lookups and the storefront are not disturbed.
  const handleEditJsonUpload = (e) => {
    const f = e.target.files[0];
    e.target.value = '';
    if (!f) return;
    const r = new FileReader();
    r.onload = (ev) => {
      try {
        const j = JSON.parse(ev.target.result);
        const mods = Array.isArray(j) ? j : j.modules;
        if (!Array.isArray(mods) || mods.length === 0) { alert('This file has no "modules" list.'); return; }
        if (!Array.isArray(j) && j.id && editingCourse && j.id !== editingCourse.id) {
          if (!window.confirm(`This file is for course id ${j.id} ("${j.title}"), but you are editing "${editingCourse.title}". Load it anyway?`)) return;
        }
        const lessons = mods.reduce((n, m) => n + (m.lessons?.length || 0), 0);
        setEditingCourse(prev => ({ ...prev, modules: mods, ...(!Array.isArray(j) && j.description ? { description: j.description } : {}) }));
        setUploadedCurriculum({ modules: mods.length, lessons, filename: f.name });
      } catch (err) { alert('Invalid JSON file.'); }
    };
    r.readAsText(f);
  };

  const handleLogout = () => { localStorage.clear(); navigate('/login'); };

  return (
    <div className="flex min-h-screen bg-gray-50 font-sans text-gray-900 relative">
      
      {/* MOBILE OVERLAY */}
      {isSidebarOpen && (
        <div 
          onClick={() => setIsSidebarOpen(false)}
          className="fixed inset-0 bg-black/50 z-20 md:hidden backdrop-blur-sm"
        />
      )}

      {/* --- SIDEBAR --- */}
      <div className={`
        fixed top-0 left-0 h-full w-64 bg-white border-r border-gray-200 z-30 transform transition-transform duration-300 ease-in-out shadow-lg flex flex-col
        ${isSidebarOpen ? 'translate-x-0' : '-translate-x-full'} 
        md:translate-x-0 md:shadow-none
      `}>
        <div className="p-6 border-b border-gray-100 flex items-center justify-between shrink-0">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 bg-gradient-to-br from-red-600 to-black rounded-xl flex items-center justify-center font-bold text-white shadow-md">A</div>
            <span className="font-bold text-xl tracking-tight text-gray-900">ADMIN</span>
          </div>
          <button onClick={() => setIsSidebarOpen(false)} className="md:hidden text-gray-500 hover:text-red-600">
            <X size={24} />
          </button>
        </div>

        <div className="p-4 flex-1 overflow-y-auto custom-scrollbar">
          <p className="text-xs font-bold text-gray-400 uppercase mb-2 px-2 mt-2">Main</p>
          <SidebarItem id="overview" icon={LayoutDashboard} label="Dashboard" activeTab={activeTab} setActiveTab={setActiveTab} closeMobileMenu={() => setIsSidebarOpen(false)} />
          <SidebarItem id="courses" icon={BookOpen} label="Courses" activeTab={activeTab} setActiveTab={setActiveTab} closeMobileMenu={() => setIsSidebarOpen(false)} />
          <SidebarItem id="users" icon={Users} label="Active Users" activeTab={activeTab} setActiveTab={setActiveTab} closeMobileMenu={() => setIsSidebarOpen(false)} />
          <SidebarItem id="deleted_users" icon={Trash2} label="Deleted Accounts" activeTab={activeTab} setActiveTab={setActiveTab} closeMobileMenu={() => setIsSidebarOpen(false)} />
          <SidebarItem id="flagged" icon={AlertCircle} label="Flagged Payments" activeTab={activeTab} setActiveTab={setActiveTab} closeMobileMenu={() => setIsSidebarOpen(false)} />
          <SidebarItem id="certificates" icon={Award} label="Certificates" activeTab={activeTab} setActiveTab={setActiveTab} closeMobileMenu={() => setIsSidebarOpen(false)} />
          <SidebarItem id="course_upgrade" icon={BookOpen} label="Course Upgrade" activeTab={activeTab} setActiveTab={setActiveTab} closeMobileMenu={() => setIsSidebarOpen(false)} />
          <SidebarItem id="newsletter" icon={Mail} label="Newsletter" activeTab={activeTab} setActiveTab={setActiveTab} closeMobileMenu={() => setIsSidebarOpen(false)} />
          <SidebarItem id="resources" icon={DownloadIcon} label="Resource Downloads" activeTab={activeTab} setActiveTab={setActiveTab} closeMobileMenu={() => setIsSidebarOpen(false)} />
          <SidebarItem id="content" icon={ClipboardCheck} label="Content Status" activeTab={activeTab} setActiveTab={setActiveTab} closeMobileMenu={() => setIsSidebarOpen(false)} />
          <p className="text-xs font-bold text-gray-400 uppercase mt-6 mb-2 px-2">Finance</p>
          <SidebarItem id="revenue" icon={DollarSign} label="Revenue & Sales" activeTab={activeTab} setActiveTab={setActiveTab} closeMobileMenu={() => setIsSidebarOpen(false)} />
          <SidebarItem id="analytics" icon={TrendingUp} label="Analytics" activeTab={activeTab} setActiveTab={setActiveTab} closeMobileMenu={() => setIsSidebarOpen(false)} />
          <p className="text-xs font-bold text-gray-400 uppercase mt-6 mb-2 px-2">System</p>
          <SidebarItem id="support" icon={Mail} label="Support Inbox" activeTab={activeTab} setActiveTab={setActiveTab} closeMobileMenu={() => setIsSidebarOpen(false)} />
          <SidebarItem id="nexus" icon={KeyRound} label="Nexus Integration" activeTab={activeTab} setActiveTab={setActiveTab} closeMobileMenu={() => setIsSidebarOpen(false)} />
          <SidebarItem id="audit" icon={FileText} label="Audit Logs" activeTab={activeTab} setActiveTab={setActiveTab} closeMobileMenu={() => setIsSidebarOpen(false)} />
          <SidebarItem id="system" icon={Activity} label="System Health" activeTab={activeTab} setActiveTab={setActiveTab} closeMobileMenu={() => setIsSidebarOpen(false)} />
          <SidebarItem id="settings" icon={Settings} label="Global Settings" activeTab={activeTab} setActiveTab={setActiveTab} closeMobileMenu={() => setIsSidebarOpen(false)} />
        </div>
        
        <div className="p-4 border-t border-gray-100 bg-white shrink-0">
            <button onClick={() => navigate('/dashboard')} className="w-full py-2 bg-gray-50 hover:bg-gray-100 text-gray-600 hover:text-black rounded-lg transition flex items-center justify-center gap-2 text-sm font-bold mb-2 border border-gray-200"><Eye size={16}/> Student View</button>
            <button onClick={handleLogout} className="w-full py-2 bg-red-50 border border-red-100 hover:bg-red-100 text-red-600 rounded-lg transition flex items-center justify-center gap-2 text-sm font-bold"><LogOut size={16}/> Log Out</button>
        </div>
      </div>

      {/* --- MAIN CONTENT --- */}
      <div className="flex-1 md:ml-64 p-4 md:p-8 bg-gray-50 min-h-screen transition-all duration-300">
        
        {/* HEADER */}
        <div className="flex justify-between items-center mb-8 bg-white p-4 rounded-xl border border-gray-200 shadow-sm sticky top-0 z-20">
          <div className="flex items-center gap-4">
            <button onClick={() => setIsSidebarOpen(true)} className="md:hidden p-2 bg-gray-100 rounded-lg text-gray-600 hover:bg-gray-200">
              <Menu size={24} />
            </button>
            <div>
              <h1 className="text-xl md:text-2xl font-bold text-gray-900 capitalize">{({ revenue: 'Revenue & Sales', system: 'System Health', flagged: 'Flagged Payments', audit: 'Audit Logs', settings: 'Global Settings', support: 'Support Inbox', course_upgrade: 'Course Upgrade', resources: 'Resource Downloads', content: 'Content Status', nexus: 'Nexus Integration' })[activeTab] || activeTab.replace('_', ' ')}</h1>
              <p className="hidden md:flex text-gray-500 text-xs mt-1 items-center gap-1"><span className={`w-2 h-2 rounded-full ${headerDb === null ? 'bg-gray-300' : headerDb ? 'bg-green-500' : 'bg-red-500'}`}></span> {headerDb === null ? 'Checking database…' : headerDb ? 'Database connected' : 'Database or API unreachable'}</p>
            </div>
          </div>

          <div className="flex items-center gap-4 md:gap-6">
             <div className="relative">
                <button onClick={() => setShowNotifications(!showNotifications)} className="p-2 bg-gray-100 rounded-full text-gray-600 hover:text-black relative transition">
                    <Bell size={20} />
                    {stats.recent_messages && stats.recent_messages.length > 0 && <span className="absolute top-0 right-0 w-3 h-3 bg-red-600 rounded-full border-2 border-white"></span>}
                </button>
                {showNotifications && (
                    <div className="absolute right-0 mt-3 w-80 bg-white border border-gray-200 rounded-xl shadow-2xl overflow-hidden animate-fade-in-up z-50">
                        <div className="p-4 border-b border-gray-100 flex justify-between items-center">
                            <span className="font-bold text-gray-900 text-sm">Notifications</span>
                            <span className="text-xs text-gray-500 cursor-pointer hover:text-black" onClick={() => setActiveTab('support')}>View All</span>
                        </div>
                        {(!stats.recent_messages || stats.recent_messages.length === 0) ? <div className="p-6 text-center text-gray-500 text-sm">No new messages</div> : stats.recent_messages.map(msg => (<div key={msg.id} className="p-4 hover:bg-gray-50 border-b border-gray-100 cursor-pointer" onClick={() => setActiveTab('support')}><div className="flex justify-between mb-1"><span className="text-gray-900 font-bold text-sm truncate w-40">{msg.subject}</span><span className="text-xs text-gray-500">{msg.time}</span></div><p className="text-xs text-gray-500">From: {msg.name}</p></div>))}
                    </div>
                )}
             </div>

             <div className="relative">
                <button onClick={() => setShowProfileMenu(!showProfileMenu)} className="flex items-center gap-3 pl-4 md:border-l border-gray-200">
                    <div className="text-right hidden md:block">
                        <p className="text-sm font-bold text-gray-900">{adminName}</p>
                        <p className="text-xs text-green-600">Super Admin</p>
                    </div>
                    <div className="w-10 h-10 bg-gradient-to-br from-red-600 to-black rounded-full flex items-center justify-center font-bold text-white shadow-lg">{adminInitials}</div>
                    <ChevronDown size={14} className="text-gray-400 hidden md:block"/>
                </button>
                {showProfileMenu && (
                    <div className="absolute right-0 mt-3 w-48 bg-white border border-gray-200 rounded-xl shadow-2xl overflow-hidden animate-fade-in-up z-50">
                        <button onClick={() => navigate('/dashboard')} className="w-full text-left px-4 py-3 text-sm text-gray-600 hover:bg-gray-50 flex items-center gap-2"><UserIcon size={16}/> Student View</button>
                        <button onClick={handleLogout} className="w-full text-left px-4 py-3 text-sm text-red-600 hover:bg-red-50 flex items-center gap-2 border-t border-gray-100"><LogOut size={16}/> Sign Out</button>
                    </div>
                )}
             </div>
          </div>
        </div>

        {/* --- OVERVIEW TAB --- */}
        {activeTab === 'overview' && (
          <div className="space-y-6 animate-fade-in">
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-6">
              <div className="bg-white p-6 rounded-xl border border-gray-200 shadow-sm"><div className="flex justify-between items-start mb-4"><div className="p-3 rounded-lg bg-green-50 text-green-600"><DollarSign size={24}/></div></div><h3 className="text-3xl font-black text-gray-900">${Number(stats.revenue || 0).toFixed(2)}</h3><p className="text-gray-500 text-xs font-bold uppercase mt-1">Total Revenue</p></div>
              <div className="bg-white p-6 rounded-xl border border-gray-200 shadow-sm"><div className="flex justify-between items-start mb-4"><div className="p-3 rounded-lg bg-blue-50 text-blue-600"><Users size={24}/></div></div><h3 className="text-3xl font-black text-gray-900">{stats.students}</h3><p className="text-gray-500 text-xs font-bold uppercase mt-1">Total Students</p></div>
              <div className="bg-white p-6 rounded-xl border border-gray-200 shadow-sm"><div className="flex justify-between items-start mb-4"><div className="p-3 rounded-lg bg-purple-50 text-purple-600"><BookOpen size={24}/></div></div><h3 className="text-3xl font-black text-gray-900">{stats.courses}</h3><p className="text-gray-500 text-xs font-bold uppercase mt-1">Total Courses</p></div>
              <div className="bg-white p-6 rounded-xl border border-gray-200 shadow-sm"><div className="flex justify-between items-start mb-4"><div className="p-3 rounded-lg bg-orange-50 text-orange-600"><Activity size={24}/></div></div><h3 className="text-3xl font-black text-gray-900">{stats.uptime}</h3><p className="text-gray-500 text-xs font-bold uppercase mt-1">Server Uptime</p></div>
            </div>
            <div className="bg-white p-6 rounded-xl border border-gray-200 shadow-sm overflow-x-auto">
                <h3 className="text-lg font-bold mb-6 text-gray-900">Revenue Overview</h3>
                <div className="h-80 min-w-[600px]">
                    <ResponsiveContainer width="100%" height="100%"><AreaChart data={stats.chart_data && stats.chart_data.length > 0 ? stats.chart_data : MOCK_REVENUE_DATA}><defs><linearGradient id="colorIncome" x1="0" y1="0" x2="0" y2="1"><stop offset="5%" stopColor="#dc2626" stopOpacity={0.3}/><stop offset="95%" stopColor="#dc2626" stopOpacity={0}/></linearGradient></defs><CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" vertical={false} /><XAxis dataKey="name" stroke="#9ca3af" axisLine={false} tickLine={false} /><YAxis stroke="#9ca3af" axisLine={false} tickLine={false} tickFormatter={val => `$${val}`} /><Tooltip contentStyle={{ backgroundColor: '#fff', border: '1px solid #e5e7eb', borderRadius: '8px', color: '#000' }} /><Area type="monotone" dataKey="revenue" stroke="#dc2626" strokeWidth={3} fillOpacity={1} fill="url(#colorIncome)" /></AreaChart></ResponsiveContainer>
                </div>
            </div>
          </div>
        )}

        {/* --- TABLES --- */}
        {['courses', 'users', 'deleted_users'].includes(activeTab) && (
            <div className="bg-white rounded-xl border border-gray-200 overflow-hidden shadow-sm">
                <div className="p-6 border-b border-gray-200 flex flex-col md:flex-row justify-between items-start md:items-center bg-white gap-4">
                    <div className="w-full flex justify-between items-center md:block">
                        <h3 className="font-bold text-lg text-gray-900 capitalize">{activeTab.replace('_', ' ')}</h3>
                    </div>
                    {(activeTab === 'users' || activeTab === 'deleted_users') && (
                        <div className="w-full md:w-80"><AdminSearch value={userSearch} onChange={setUserSearch} placeholder="Search by name or email" testId="users-search" /></div>
                    )}
                    {activeTab === 'courses' && (
                        <div className="flex flex-col md:flex-row gap-3 w-full md:w-auto">
                            <div className="relative w-full md:w-64">
                                <Search className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" size={18} />
                                <AdminSearch value={courseSearch} onChange={setCourseSearch} placeholder="Search courses" testId="courses-search" className="-ml-10 w-[calc(100%+2.5rem)]" />
                            </div>
                            <button onClick={handleOpenModal} className="flex items-center justify-center gap-2 px-5 py-2.5 bg-red-600 text-white rounded-lg hover:bg-red-700 transition font-bold shadow-lg shadow-red-200 w-full md:w-auto"><Plus size={18} /> Add</button>
                        </div>
                    )}
                </div>
                
                <div className="overflow-x-auto">
                    <table className="w-full text-left min-w-[800px]">
                        <thead className="bg-gray-100 text-gray-600 text-xs uppercase font-bold tracking-wider">
                            <tr>
                                {activeTab === 'courses' && <><th className="px-6 py-4">Title</th><th className="px-6 py-4">Price</th><th className="px-6 py-4">Category</th><th className="px-6 py-4">Modules</th><th className="px-6 py-4 text-right">Actions</th></>}
                                {(activeTab === 'users' || activeTab === 'deleted_users') && <><th className="px-6 py-4">User</th><th className="px-6 py-4">Role</th><th className="px-6 py-4">Status</th><th className="px-6 py-4 text-right">Actions</th></>}
                                {activeTab === 'audit' && <><th className="px-6 py-4">Action</th><th className="px-6 py-4">Admin</th><th className="px-6 py-4">Details</th><th className="px-6 py-4">Time</th></>}
                            </tr>
                        </thead>
                        <tbody className="divide-y divide-gray-200 text-sm">
                            {activeTab === 'courses' && courses.filter(c => !courseSearch.trim() || `${c.title} ${c.category || ''}`.toLowerCase().includes(courseSearch.trim().toLowerCase())).map(c => (<tr key={c.id} className="hover:bg-gray-50 transition"><td className="px-6 py-4 font-bold text-gray-900">{c.title}</td><td className="px-6 py-4 text-green-600 font-bold">${c.price}</td><td className="px-6 py-4"><span className="bg-gray-100 text-gray-600 px-2 py-1 rounded text-xs border border-gray-200">{c.category}</span></td><td className="px-6 py-4 text-gray-500">{c.modules?.length}</td><td className="px-6 py-4 text-right flex justify-end gap-2"><button onClick={()=>{setEditingCourse(c);setUploadedCurriculum(null);setLearnerMode('clamp');setIsEditModalOpen(true)}} title="Edit Course" className="text-blue-600 bg-blue-50 p-2 rounded hover:bg-blue-100"><Edit size={18}/></button><button onClick={()=>handleDeleteCourse(c.id)} title="Delete Course" className="text-red-600 bg-red-50 p-2 rounded hover:bg-red-100"><Archive size={18}/></button></td></tr>))}
                            {activeTab === 'users' && users.map(u => (<tr key={u.id} className="hover:bg-gray-50 transition"><td className="px-6 py-4"><div className="font-bold text-gray-900 flex items-center gap-2">{u.name}{!u.account_setup_complete && <span className="px-2 py-0.5 rounded text-xs font-bold bg-yellow-100 text-yellow-700 border border-yellow-200">Guest</span>}</div><div className="text-xs text-gray-500">{u.email}</div>{u.signup_source === 'guest_checkout' && <div className="text-xs text-gray-400 mt-0.5">Origin: Guest Checkout</div>}</td><td className="px-6 py-4"><span className={`px-2 py-1 rounded text-xs font-bold border ${u.role === 'Admin' ? 'bg-purple-100 border-purple-200 text-purple-700' : 'bg-blue-50 border-blue-200 text-blue-700'}`}>{u.role}</span></td><td className="px-6 py-4">{u.status === 'Banned' ? <span className="text-red-600 font-bold">Banned</span> : <span className="text-green-600 font-bold">Active</span>}</td><td className="px-6 py-4 text-right flex justify-end gap-2"><button onClick={()=>setFootprintUserId(u.id)} title="Digital footprint" className="p-2 bg-gray-100 text-gray-700 rounded hover:bg-gray-200"><Fingerprint size={18}/></button><button onClick={()=>openGrantAccessModal(u)} title="Grant Course Access" className="p-2 bg-green-50 text-green-600 rounded hover:bg-green-100"><Unlock size={18}/></button><button onClick={()=>handleSendReset(u)} title="Send Password Reset" className="p-2 bg-blue-50 text-blue-600 rounded hover:bg-blue-100"><KeyRound size={18}/></button><button onClick={()=>handleToggleAdmin(u)} title={u.role === 'Admin' ? "Demote" : "Promote"} className="p-2 bg-purple-50 text-purple-600 rounded hover:bg-purple-100"><Shield size={18}/></button><button onClick={()=>u.status==='Banned'?handleUnban(u):openBanModal(u)} title={u.status === 'Banned' ? "Unban" : "Ban"} className="p-2 bg-orange-50 text-orange-600 rounded hover:bg-orange-100"><Ban size={18}/></button><button onClick={()=>handleDeleteUser(u)} title="Delete User" className="p-2 bg-red-50 text-red-600 rounded hover:bg-red-100"><Trash2 size={18}/></button></td></tr>))}
                            {activeTab === 'deleted_users' && users.map(u => (<tr key={u.id} className="hover:bg-gray-50 transition"><td className="px-6 py-4"><div className="font-bold text-gray-900">{u.name}</div><div className="text-xs text-gray-500">{u.email}</div></td><td className="px-6 py-4"><span className={`px-2 py-1 rounded text-xs font-bold border ${u.role === 'Admin' ? 'bg-purple-100 border-purple-200 text-purple-700' : 'bg-blue-50 border-blue-200 text-blue-700'}`}>{u.role}</span></td><td className="px-6 py-4"><span className="text-red-500 font-bold">Deleted</span></td><td className="px-6 py-4 text-right flex justify-end gap-2"><button onClick={()=>setFootprintUserId(u.id)} title="Digital footprint" className="p-2 bg-gray-100 text-gray-700 rounded hover:bg-gray-200"><Fingerprint size={18}/></button><button onClick={()=>handleRestoreUser(u)} title="Restore User" className="p-2 bg-green-50 text-green-600 rounded hover:bg-green-100"><RefreshCcw size={18}/></button></td></tr>))}
                            {activeTab === 'audit' && logs.map((l,i) => (<tr key={i} className="hover:bg-gray-50 transition"><td className="px-6 py-4 font-bold text-gray-900">{l.action}</td><td className="px-6 py-4 text-gray-500">{l.admin}</td><td className="px-6 py-4 italic text-gray-600">{l.details}</td><td className="px-6 py-4 text-gray-500">{l.date}</td></tr>))}
                        {(activeTab === 'users' || activeTab === 'deleted_users') && users.length === 0 && (<tr><td colSpan={4} className="px-6 py-12 text-center text-gray-400" data-testid="users-empty">{userQ ? `No users match "${userQ}".` : (activeTab === 'users' ? 'No users yet.' : 'No deleted accounts.')}</td></tr>)}
                            {activeTab === 'courses' && courseSearch.trim() && !courses.some(c => `${c.title} ${c.category || ''}`.toLowerCase().includes(courseSearch.trim().toLowerCase())) && (<tr><td colSpan={5} className="px-6 py-12 text-center text-gray-400">No courses match "{courseSearch.trim()}".</td></tr>)}
                        </tbody>
                    </table>
                    {(activeTab === 'users' || activeTab === 'deleted_users') && users.length > 0 && (
                        <p className="px-6 py-3 text-xs text-gray-500 border-t border-gray-100" data-testid="users-count">
                            {userTotal > users.length ? `Showing the newest ${users.length} of ${userTotal} ${userQ ? 'matches' : 'users'}. Type a name or email to find someone else.` : `${userTotal} ${userQ ? (userTotal === 1 ? 'match' : 'matches') : (userTotal === 1 ? 'user' : 'users')}`}
                        </p>
                    )}
                </div>
            </div>
        )}

        {/* CERTIFICATES TAB */}
        {activeTab === 'certificates' && <CertificatesPanel />}
        {activeTab === 'flagged' && <FlaggedPaymentsPanel />}
        {activeTab === 'revenue' && <RevenuePanel />}

        {/* NEWSLETTER TAB */}
        {activeTab === 'newsletter' && <NewsletterPanel />}
        {activeTab === 'course_upgrade' && <CourseUpgradePanel />}
        {activeTab === 'resources' && <ResourcesPanel />}
        {activeTab === 'content' && <ContentPanel courses={courses} />}
        {activeTab === 'audit' && <AuditLogsPanel />}
        {activeTab === 'nexus' && <NexusPanel />}

        {/* SUPPORT TAB */}
        {activeTab === 'support' && (
            <div className="bg-white rounded-xl border border-gray-200 overflow-hidden shadow-sm h-[80vh] flex flex-col">
                <div className="p-6 border-b border-gray-200 bg-gray-50 flex justify-between items-center">
                    <h3 className="font-bold text-lg flex items-center gap-2 text-gray-900"><Mail className="text-blue-600"/> Support Inbox</h3>
                    <div className="flex items-center gap-3">
                        <AdminSearch value={supportSearch} onChange={setSupportSearch} placeholder="Search name, email or subject" testId="support-search" className="w-64" />
                        <span className="bg-blue-100 text-blue-700 text-xs font-bold px-2 py-1 rounded">{messages.length} Messages</span>
                    </div>
                </div>
                <div className="divide-y divide-gray-200 overflow-y-auto flex-1 custom-scrollbar">
                    {messages.length === 0 ? <div className="p-20 text-center text-gray-500 italic">{supportQ ? `No messages match "${supportQ}".` : 'No support messages received yet.'}</div> : messages.map(msg => (
                        <div key={msg.id} className={`p-6 transition cursor-pointer group ${msg.is_read ? 'opacity-50 hover:opacity-80 bg-gray-50' : 'hover:bg-gray-50'}`}>
                            <div className="flex justify-between mb-2">
                                <div className="flex items-center gap-3">
                                    <div className="w-10 h-10 rounded-full bg-gradient-to-br from-blue-500 to-indigo-600 flex items-center justify-center font-bold text-white shadow">{msg.name.charAt(0).toUpperCase()}</div>
                                    <div>
                                        <h4 className="font-bold text-gray-900 group-hover:text-blue-600 transition flex items-center gap-2">{msg.subject}{!msg.is_read && <span className="bg-red-500 text-white text-[10px] px-2 rounded-full">New</span>}</h4>
                                        <p className="text-xs text-gray-500">From: <span className="text-gray-900 font-medium">{msg.name}</span> &lt;{msg.email}&gt;</p>
                                    </div>
                                </div>
                                <span className="text-xs text-gray-400 font-mono">{msg.date}</span>
                            </div>
                            <div className="pl-13 ml-13 mt-3 bg-gray-50 p-4 rounded-lg border border-gray-200"><p className="text-sm text-gray-700 leading-relaxed">{msg.message}</p></div>
                            <div className="mt-3 flex justify-end gap-2 opacity-0 group-hover:opacity-100 transition">
                                {!msg.is_read && (<button onClick={() => initiateCloseTicket(msg.id)} title="Close Ticket" className="text-xs bg-gray-800 text-white px-3 py-1 rounded hover:bg-black flex items-center gap-1 shadow-md"><CheckSquare size={12}/> Close Ticket</button>)}
                            </div>
                        </div>
                    ))}
                </div>
            </div>
        )}

        {/* SYSTEM HEALTH TAB (Restored) */}
        {activeTab === 'system' && (
            <div className="space-y-6">
                {!systemHealth ? (
                  <div className="text-center py-20 text-gray-400">Loading system health...</div>
                ) : (
                <>
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                    {/* Live Status */}
                    <div className="bg-white p-6 rounded-xl border border-gray-200 shadow-sm">
                        <h3 className="font-bold mb-6 flex items-center gap-2 text-red-600"><Activity size={20} /> Live System Status <span className="ml-auto text-xs text-gray-400 font-normal">Auto-refreshes every 10s</span></h3>
                        <div className="space-y-4">
                            <div className="flex justify-between items-center p-4 bg-gray-50 rounded-lg border border-gray-200">
                                <span className="text-gray-700 font-medium">Database Connection</span>
                                {systemHealth.db_connected
                                  ? <span className="text-green-700 flex items-center gap-2 text-sm font-bold bg-green-100 px-3 py-1 rounded-full border border-green-200"><CheckCircle size={14}/> Connected</span>
                                  : <span className="text-red-700 flex items-center gap-2 text-sm font-bold bg-red-100 px-3 py-1 rounded-full border border-red-200">Disconnected</span>
                                }
                            </div>
                            <div className="flex justify-between items-center p-4 bg-gray-50 rounded-lg border border-gray-200">
                                <span className="text-gray-700 font-medium">DB Response Time</span>
                                <span className={`text-sm font-bold font-mono ${systemHealth.db_response_ms < 50 ? 'text-green-600' : systemHealth.db_response_ms < 200 ? 'text-yellow-600' : 'text-red-600'}`}>{systemHealth.db_response_ms}ms</span>
                            </div>
                            <div className="flex justify-between items-center p-4 bg-gray-50 rounded-lg border border-gray-200">
                                <span className="text-gray-700 font-medium">Stripe Integration</span>
                                {systemHealth.stripe_active
                                  ? <span className={`text-sm font-bold flex items-center gap-2 ${systemHealth.stripe_mode === 'live' ? 'text-green-700' : 'text-yellow-700'}`}><div className={`w-2 h-2 rounded-full animate-pulse ${systemHealth.stripe_mode === 'live' ? 'bg-green-500' : 'bg-yellow-500'}`}></div> {systemHealth.stripe_mode === 'live' ? 'Live mode' : 'Test mode'}</span>
                                  : <span className="text-red-600 text-sm font-bold">{systemHealth.stripe_mode === 'missing' ? 'Key Missing' : 'Check key / environment'}</span>
                                }
                            </div>
                            <div className="flex justify-between items-center p-4 bg-gray-50 rounded-lg border border-gray-200">
                                <span className="text-gray-700 font-medium">CPU Usage</span>
                                <div className="flex items-center gap-3">
                                    <div className="w-32 bg-gray-200 rounded-full h-2"><div className={`h-2 rounded-full transition-all ${systemHealth.cpu_percent > 80 ? 'bg-red-500' : systemHealth.cpu_percent > 50 ? 'bg-yellow-500' : 'bg-green-500'}`} style={{ width: `${systemHealth.cpu_percent}%` }}></div></div>
                                    <span className="text-sm font-bold font-mono text-gray-700 w-12 text-right">{systemHealth.cpu_percent}%</span>
                                </div>
                            </div>
                            <div className="flex justify-between items-center p-4 bg-gray-50 rounded-lg border border-gray-200">
                                <span className="text-gray-700 font-medium">Memory Usage</span>
                                <div className="flex items-center gap-3">
                                    <div className="w-32 bg-gray-200 rounded-full h-2"><div className={`h-2 rounded-full transition-all ${systemHealth.memory_percent > 80 ? 'bg-red-500' : systemHealth.memory_percent > 60 ? 'bg-yellow-500' : 'bg-blue-500'}`} style={{ width: `${systemHealth.memory_percent}%` }}></div></div>
                                    <span className="text-sm font-bold font-mono text-gray-700 w-12 text-right">{systemHealth.memory_percent}%</span>
                                </div>
                            </div>
                            <div className="flex justify-between items-center p-4 bg-gray-50 rounded-lg border border-gray-200">
                                <span className="text-gray-700 font-medium">Disk Usage</span>
                                <div className="flex items-center gap-3">
                                    <div className="w-32 bg-gray-200 rounded-full h-2"><div className={`h-2 rounded-full transition-all ${systemHealth.disk_percent > 80 ? 'bg-red-500' : 'bg-blue-500'}`} style={{ width: `${systemHealth.disk_percent}%` }}></div></div>
                                    <span className="text-sm font-bold font-mono text-gray-700 w-12 text-right">{systemHealth.disk_percent}%</span>
                                </div>
                            </div>
                        </div>
                    </div>

                    {/* Quick Stats */}
                    <div className="bg-white p-6 rounded-xl border border-gray-200 shadow-sm">
                        <h3 className="font-bold mb-6 text-gray-900">Quick Stats</h3>
                        <div className="grid grid-cols-2 gap-4 mb-6">
                            <div className="bg-gray-50 p-6 rounded-xl border border-gray-200 text-center">
                                <p className="text-4xl font-black text-gray-900">{systemHealth.total_users}</p>
                                <p className="text-sm text-gray-500 mt-2">Total Users</p>
                            </div>
                            <div className="bg-gray-50 p-6 rounded-xl border border-gray-200 text-center">
                                <p className="text-4xl font-black text-gray-900">{systemHealth.total_enrollments}</p>
                                <p className="text-sm text-gray-500 mt-2">Total Enrollments</p>
                            </div>
                        </div>
                        <div className="grid grid-cols-3 gap-3">
                            <div className="bg-green-50 border border-green-100 p-4 rounded-lg text-center">
                                <p className="text-xl font-black text-green-600">{systemHealth.cpu_percent}%</p>
                                <p className="text-xs text-green-700 mt-1">CPU</p>
                            </div>
                            <div className="bg-blue-50 border border-blue-100 p-4 rounded-lg text-center">
                                <p className="text-xl font-black text-blue-600">{systemHealth.memory_percent}%</p>
                                <p className="text-xs text-blue-700 mt-1">Memory</p>
                            </div>
                            <div className="bg-purple-50 border border-purple-100 p-4 rounded-lg text-center">
                                <p className="text-xl font-black text-purple-600">{systemHealth.disk_percent}%</p>
                                <p className="text-xs text-purple-700 mt-1">Disk</p>
                            </div>
                        </div>
                        <p className="text-xs text-gray-400 mt-4 text-right font-mono">Last updated: {new Date(systemHealth.timestamp + 'Z').toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })}</p>
                    </div>
                </div>

                {/* Configuration + operations */}
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                    <div className="bg-white p-6 rounded-xl border border-gray-200 shadow-sm">
                        <h3 className="font-bold mb-4 text-gray-900">Configuration checks</h3>
                        <ul className="space-y-3">
                            {(systemHealth.checks || []).map(c => (
                                <li key={c.id} className="flex items-start gap-3 text-sm">
                                    <span className={`mt-0.5 shrink-0 w-5 h-5 rounded-full flex items-center justify-center text-xs font-bold ${c.ok ? 'bg-green-100 text-green-700' : c.level === 'warn' ? 'bg-yellow-100 text-yellow-700' : 'bg-red-100 text-red-700'}`}>{c.ok ? '✓' : '!'}</span>
                                    <span><span className="font-bold text-gray-900">{c.label}</span><span className={`block text-xs ${c.ok ? 'text-gray-500' : c.level === 'warn' ? 'text-yellow-700' : 'text-red-600'}`}>{c.detail}</span></span>
                                </li>
                            ))}
                        </ul>
                    </div>
                    <div className="bg-white p-6 rounded-xl border border-gray-200 shadow-sm space-y-5">
                        <div>
                            <h3 className="font-bold mb-3 text-gray-900">Deployment</h3>
                            <div className="space-y-2 text-sm">
                                <div className="flex justify-between"><span className="text-gray-500">Environment</span><span className="font-mono text-gray-800">{systemHealth.environment || 'not reported'}</span></div>
                                <div className="flex justify-between"><span className="text-gray-500">Release</span><span className="font-mono text-gray-800">{systemHealth.release || 'not reported'}</span></div>
                                <div className="flex justify-between"><span className="text-gray-500">Server running for</span><span className="font-mono text-gray-800">{systemHealth.process_uptime}</span></div>
                                <div className="flex justify-between items-center"><span className="text-gray-500">Database migration</span>
                                    {systemHealth.db_up_to_date === null || systemHealth.db_up_to_date === undefined
                                      ? <span className="font-mono text-gray-500">{systemHealth.db_revision || 'unknown'}</span>
                                      : systemHealth.db_up_to_date
                                        ? <span className="text-green-700 font-bold text-xs bg-green-100 px-2 py-0.5 rounded-full border border-green-200">Up to date</span>
                                        : <span className="text-red-700 font-bold text-xs bg-red-100 px-2 py-0.5 rounded-full border border-red-200" title={`database ${systemHealth.db_revision} / code ${systemHealth.db_head_revision}`}>Migration pending</span>}
                                </div>
                            </div>
                        </div>
                        <div>
                            <h3 className="font-bold mb-3 text-gray-900">Needs attention</h3>
                            <div className="grid grid-cols-2 gap-3 text-center">
                                {[
                                  ['Flagged payments', systemHealth.ops?.pending_flagged_payments, 'flagged'],
                                  ['Unread messages', systemHealth.ops?.unread_messages, 'support'],
                                  ['Unverified enrollments', systemHealth.ops?.unverified_enrollments, 'revenue'],
                                  ['Digest drafts to review', systemHealth.ops?.draft_digests, 'newsletter'],
                                  ['Newsletter subscribers', systemHealth.ops?.newsletter_subscribers, 'newsletter'],
                                ].map(([label, n, tab]) => (
                                  <button key={label} onClick={() => setActiveTab(tab)} className={`p-3 rounded-lg border text-left hover:bg-gray-50 ${label !== 'Newsletter subscribers' && n > 0 ? 'border-yellow-200 bg-yellow-50' : 'border-gray-200'}`}>
                                    <p className="text-2xl font-black text-gray-900">{n ?? '—'}</p><p className="text-xs text-gray-500">{label}</p>
                                  </button>
                                ))}
                            </div>
                            <p className="text-xs text-gray-400 mt-3">Last weekly digest sent: {systemHealth.ops?.last_digest_sent_at ? new Date(systemHealth.ops.last_digest_sent_at + 'Z').toLocaleString() : 'never'}{systemHealth.ops?.queued_digests ? ` · ${systemHealth.ops.queued_digests} queued` : ''}</p>
                            {(() => {
                              const o = systemHealth.ops || {};
                              const lastDraft = o.last_auto_draft_at ? new Date(o.last_auto_draft_at + 'Z') : null;
                              const draftLate = !lastDraft || (Date.now() - lastDraft.getTime()) / 86400000 > 8;
                              const cutoff = o.legacy_cutoff_utc ? new Date(o.legacy_cutoff_utc) : null;
                              const daysLeft = cutoff ? Math.ceil((cutoff.getTime() - Date.now()) / 86400000) : null;
                              const pending = o.legacy_not_upgraded || 0;
                              const upgradeBad = cutoff && !o.legacy_closed && pending > 0 && daysLeft <= 14;
                              return (
                                <div className="mt-4 space-y-2 text-sm" data-testid="launch-status">
                                  <div className={`p-3 rounded-lg border ${draftLate ? 'border-yellow-200 bg-yellow-50' : 'border-gray-200 bg-gray-50'}`}>
                                    <p className="font-bold text-gray-900">Weekly digest drafts</p>
                                    <p className="text-xs text-gray-600">Last automatic draft: {lastDraft ? lastDraft.toLocaleString() : 'never'}{draftLate ? ' - the Monday scheduler may not be running (check the Railway cron job and CRON_SECRET).' : ''}</p>
                                  </div>
                                  <button onClick={() => setActiveTab('course_upgrade')} className={`w-full text-left p-3 rounded-lg border ${upgradeBad ? 'border-red-200 bg-red-50' : 'border-gray-200 bg-gray-50'} hover:bg-gray-100`}>
                                    <p className="font-bold text-gray-900">Course Upgrade</p>
                                    <p className="text-xs text-gray-600">
                                      {!o.legacy_courses ? 'No old courses left to retire.'
                                        : o.legacy_closed ? 'Old courses are closed.'
                                        : `Old courses close ${cutoff ? cutoff.toLocaleString() : ''}${daysLeft !== null ? ` (${daysLeft} day${daysLeft === 1 ? '' : 's'} left)` : ''}.`}
                                      {o.legacy_courses && !o.legacy_closed ? ` ${pending} of ${o.legacy_courses} not yet upgraded.` : ''}
                                      {upgradeBad ? ' Run the upgrade now.' : ''}
                                    </p>
                                  </button>
                                  <button onClick={() => setActiveTab('resources')} className="w-full text-left p-3 rounded-lg border border-gray-200 bg-gray-50 hover:bg-gray-100">
                                    <p className="font-bold text-gray-900">Resource downloads</p>
                                    <p className="text-xs text-gray-600">{o.resource_downloads_7d ?? 0} in the last 7 days</p>
                                  </button>
                                </div>
                              );
                            })()}
                        </div>
                    </div>
                </div>

                {/* Full-width CPU chart */}
                <div className="bg-white p-6 rounded-xl border border-gray-200 shadow-sm">
                    <div className="flex justify-between items-center mb-4">
                        <h3 className="font-bold text-gray-900">CPU Load — Real-time</h3>
                        <span className="text-xs text-gray-400 font-mono">Updates every 10s</span>
                    </div>
                    <div style={{ height: '280px' }}>
                        <ResponsiveContainer width="100%" height="100%">
                            <LineChart data={serverLoadHistory}>
                                <defs>
                                    <linearGradient id="cpuGrad" x1="0" y1="0" x2="0" y2="1">
                                        <stop offset="5%" stopColor="#dc2626" stopOpacity={0.2}/>
                                        <stop offset="95%" stopColor="#dc2626" stopOpacity={0}/>
                                    </linearGradient>
                                </defs>
                                <CartesianGrid stroke="#e5e7eb" strokeDasharray="3 3" vertical={false}/>
                                <XAxis hide/>
                                <YAxis domain={[0, 100]} stroke="#9ca3af" axisLine={false} tickLine={false} tickFormatter={v => `${v}%`}/>
                                <Tooltip contentStyle={{ backgroundColor: '#fff', border: '1px solid #e5e7eb', borderRadius: '8px' }} formatter={v => [`${v}%`, 'CPU Load']}/>
                                <Line type="monotone" dataKey="load" stroke="#dc2626" strokeWidth={3} dot={false} isAnimationActive={false}/>
                            </LineChart>
                        </ResponsiveContainer>
                    </div>
                    <div className="flex justify-between text-xs text-gray-400 font-mono mt-2">
                        <span>2 min ago</span>
                        <span>Now</span>
                    </div>
                </div>
                </>
                )}
            </div>
        )}

        <MaintenanceModal open={!!maintModal} editing={maintModal === 'edit'} busy={maintBusy} error={maintError} onConfirm={confirmMaintenance} onCancel={() => setMaintModal(null)} />

        {/* SETTINGS TAB */}
        {activeTab === 'settings' && (
            <div className="bg-white rounded-xl border border-gray-200 p-6 md:p-8 max-w-3xl shadow-sm">
                <h3 className="font-bold mb-8 text-2xl text-gray-900 flex items-center gap-3"><Settings className="text-gray-400"/> Global Configurations</h3>
                <div className="space-y-6">
                    <div className="flex items-center justify-between p-6 bg-gray-50 rounded-xl border border-gray-200">
                        <div><h4 className="font-bold text-gray-900 text-lg">Maintenance Mode</h4><p className="text-sm text-gray-500 mt-1">If enabled, non-admin users will see a "Under Maintenance" page.</p>
                          {settings.maintenance && (
                            <p className="text-sm font-semibold text-red-700 mt-2" data-testid="maintenance-status">
                              {settings.maintenance_until
                                ? <>ON until {new Date(settings.maintenance_until).toLocaleString(undefined, { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })} ({tzName()}). </>
                                : <>ON with no end time. </>}
                              <button type="button" onClick={() => { setMaintError(''); setMaintModal('edit'); }} className="underline font-bold" data-testid="maintenance-change">{settings.maintenance_until ? 'Change end time' : 'Set an end time'}</button>
                            </p>
                          )}
                        </div>
                        <button data-testid="maintenance-toggle" aria-pressed={!!settings.maintenance} aria-label="Maintenance mode" onClick={onMaintenanceToggle} className={`w-14 h-8 rounded-full p-1 transition-colors duration-300 ${settings.maintenance ? 'bg-red-600' : 'bg-gray-300'}`}><div className={`w-6 h-6 bg-white rounded-full transform transition-transform duration-300 shadow-md ${settings.maintenance ? 'translate-x-6' : 'translate-x-0'}`} /></button>
                    </div>
                    <div className="flex items-center justify-between p-6 bg-gray-50 rounded-xl border border-gray-200">
                        <div><h4 className="font-bold text-gray-900 text-lg">Allow New Registrations</h4><p className="text-sm text-gray-500 mt-1">Toggle to pause new user signups temporarily.</p></div>
                        <button onClick={() => toggleSetting('registrations')} className={`w-14 h-8 rounded-full p-1 transition-colors duration-300 ${settings.registrations ? 'bg-green-600' : 'bg-gray-300'}`}><div className={`w-6 h-6 bg-white rounded-full transform transition-transform duration-300 shadow-md ${settings.registrations ? 'translate-x-6' : 'translate-x-0'}`} /></button>
                    </div>
                </div>
            </div>
        )}

        {/* --- ANALYTICS TAB --- */}
        {activeTab === 'analytics' && (
          <div className="space-y-6">
            {!analytics ? (
              <div className="text-center py-20 text-gray-400">Loading analytics...</div>
            ) : (
              <>
                {/* Range selector */}
                <div className="flex items-center justify-between flex-wrap gap-3">
                  <p className="text-sm text-gray-500">Charts and period figures cover the selected range. Funnel and totals are all-time.</p>
                  <div className="flex gap-2">
                    {[[7, '7 days'], [30, '30 days'], [90, '90 days'], [365, '1 year']].map(([d, l]) => (
                      <button key={d} onClick={() => setAnalyticsDays(d)} className={`px-3 py-1.5 rounded-lg text-xs font-bold border transition ${analyticsDays === d ? 'bg-black text-white border-black' : 'bg-white text-gray-600 border-gray-200 hover:bg-gray-50'}`}>{l}</button>
                    ))}
                  </div>
                </div>

                {/* Key Metrics Row */}
                <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                  <div className="bg-white p-5 rounded-xl border border-gray-200 shadow-sm">
                    <p className="text-xs font-bold text-gray-400 uppercase mb-1">Total Revenue</p>
                    <p className="text-2xl font-black text-gray-900">${analytics.key_metrics.total_revenue.toFixed(2)}</p>
                  </div>
                  <div className="bg-white p-5 rounded-xl border border-gray-200 shadow-sm">
                    <p className="text-xs font-bold text-gray-400 uppercase mb-1">Conversion Rate</p>
                    <p className="text-2xl font-black text-green-600">{analytics.conversion_rate}%</p>
                    <p className="text-xs text-gray-400 mt-1">Registered → Paid</p>
                  </div>
                  <div className="bg-white p-5 rounded-xl border border-gray-200 shadow-sm">
                    <p className="text-xs font-bold text-gray-400 uppercase mb-1">Avg Revenue / User</p>
                    <p className="text-2xl font-black text-gray-900">${Number(analytics.key_metrics.avg_revenue_per_user).toFixed(2)}</p>
                  </div>
                  <div className="bg-white p-5 rounded-xl border border-gray-200 shadow-sm">
                    <p className="text-xs font-bold text-gray-400 uppercase mb-1">Bundle Rate</p>
                    <p className="text-2xl font-black text-purple-600">{analytics.bundle_rate}%</p>
                    <p className="text-xs text-gray-400 mt-1">Of paid users</p>
                  </div>
                </div>

                <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                  <div className="bg-white p-5 rounded-xl border border-gray-200 shadow-sm">
                    <p className="text-xs font-bold text-gray-400 uppercase mb-1">Revenue ({analyticsDays === 365 ? '1 year' : `${analyticsDays} days`})</p>
                    <p className="text-2xl font-black text-gray-900">${analytics.key_metrics.period_revenue.toFixed(2)}</p>
                  </div>
                  <div className="bg-white p-5 rounded-xl border border-gray-200 shadow-sm">
                    <p className="text-xs font-bold text-gray-400 uppercase mb-1">New sign-ups ({analyticsDays === 365 ? '1 year' : `${analyticsDays} days`})</p>
                    <p className="text-2xl font-black text-gray-900">{analytics.key_metrics.period_signups}</p>
                  </div>
                  <div className="bg-white p-5 rounded-xl border border-gray-200 shadow-sm">
                    <p className="text-xs font-bold text-gray-400 uppercase mb-1">Certificates issued</p>
                    <p className="text-2xl font-black text-gray-900">{analytics.key_metrics.certificates_issued}</p>
                  </div>
                  <div className="bg-white p-5 rounded-xl border border-gray-200 shadow-sm">
                    <p className="text-xs font-bold text-gray-400 uppercase mb-1">Newsletter subscribers</p>
                    <p className="text-2xl font-black text-gray-900">{analytics.key_metrics.newsletter_subscribers}</p>
                  </div>
                </div>

                {/* Funnel + Action Items */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                  <div className="bg-white p-6 rounded-xl border border-gray-200 shadow-sm">
                    <h3 className="font-bold text-gray-900 mb-4 flex items-center gap-2"><TrendingUp size={18} className="text-red-600"/> Conversion Funnel</h3>
                    <div className="space-y-3">
                      {analytics.funnel.map((f, i) => (
                        <div key={i}>
                          <div className="flex justify-between text-sm mb-1">
                            <span className="font-medium text-gray-700">{f.stage}</span>
                            <span className="font-bold text-gray-900">{f.count} <span className="text-gray-400 font-normal">({f.pct}%)</span></span>
                          </div>
                          <div className="w-full bg-gray-100 rounded-full h-2.5">
                            <div className="bg-red-600 h-2.5 rounded-full transition-all" style={{ width: `${Math.min(100, Math.max(0, f.pct))}%` }}></div>
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                  <div className="bg-white p-6 rounded-xl border border-gray-200 shadow-sm">
                    <h3 className="font-bold text-gray-900 mb-4 flex items-center gap-2"><AlertCircle size={18} className="text-orange-500"/> Action Items</h3>
                    <div className="space-y-3">
                      <div className="flex items-center justify-between p-3 bg-orange-50 border border-orange-100 rounded-lg">
                        <div><p className="font-bold text-orange-800 text-sm">Registered, Never Purchased</p><p className="text-xs text-orange-600">Target with email campaign</p></div>
                        <span className="text-2xl font-black text-orange-600">{analytics.key_metrics.never_purchased}</span>
                      </div>
                      <div className="flex items-center justify-between p-3 bg-blue-50 border border-blue-100 rounded-lg">
                        <div><p className="font-bold text-blue-800 text-sm">Purchased, Never Started</p><p className="text-xs text-blue-600">Send onboarding nudge</p></div>
                        <span className="text-2xl font-black text-blue-600">{analytics.key_metrics.purchased_never_started}</span>
                      </div>
                      <div className="flex items-center justify-between p-3 bg-yellow-50 border border-yellow-100 rounded-lg">
                        <div><p className="font-bold text-yellow-800 text-sm">Started, Never Completed</p><p className="text-xs text-yellow-600">At risk of churn</p></div>
                        <span className="text-2xl font-black text-yellow-600">{analytics.key_metrics.started_never_completed}</span>
                      </div>
                    </div>
                  </div>
                </div>

                {/* Revenue Chart 30 days */}
                <div className="bg-white p-6 rounded-xl border border-gray-200 shadow-sm overflow-x-auto">
                  <h3 className="font-bold text-gray-900 mb-4">Revenue — Last {analyticsDays === 365 ? 'Year' : `${analyticsDays} Days`}</h3>
                  <div className="h-64 min-w-[600px]">
                    <ResponsiveContainer width="100%" height="100%">
                      <AreaChart data={analytics.revenue_chart}>
                        <defs><linearGradient id="revGrad" x1="0" y1="0" x2="0" y2="1"><stop offset="5%" stopColor="#dc2626" stopOpacity={0.3}/><stop offset="95%" stopColor="#dc2626" stopOpacity={0}/></linearGradient></defs>
                        <CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" vertical={false}/>
                        <XAxis dataKey="date" stroke="#9ca3af" axisLine={false} tickLine={false} tick={{ fontSize: 11 }} interval={analyticsDays > 30 ? Math.floor(analyticsDays / 8) : 4}/>
                        <YAxis stroke="#9ca3af" axisLine={false} tickLine={false} tickFormatter={v => `$${v}`}/>
                        <Tooltip contentStyle={{ backgroundColor: '#fff', border: '1px solid #e5e7eb', borderRadius: '8px' }} formatter={v => [`$${v}`, 'Revenue']}/>
                        <Area type="monotone" dataKey="revenue" stroke="#dc2626" strokeWidth={2} fillOpacity={1} fill="url(#revGrad)"/>
                      </AreaChart>
                    </ResponsiveContainer>
                  </div>
                </div>

                {/* User Growth Chart */}
                <div className="bg-white p-6 rounded-xl border border-gray-200 shadow-sm overflow-x-auto">
                  <h3 className="font-bold text-gray-900 mb-4">User Registrations — Last {analyticsDays === 365 ? 'Year' : `${analyticsDays} Days`}</h3>
                  <div className="h-64 min-w-[600px]">
                    <ResponsiveContainer width="100%" height="100%">
                      <AreaChart data={analytics.growth}>
                        <defs><linearGradient id="growthGrad" x1="0" y1="0" x2="0" y2="1"><stop offset="5%" stopColor="#6366f1" stopOpacity={0.3}/><stop offset="95%" stopColor="#6366f1" stopOpacity={0}/></linearGradient></defs>
                        <CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" vertical={false}/>
                        <XAxis dataKey="date" stroke="#9ca3af" axisLine={false} tickLine={false} tick={{ fontSize: 11 }} interval={analyticsDays > 30 ? Math.floor(analyticsDays / 8) : 4}/>
                        <YAxis stroke="#9ca3af" axisLine={false} tickLine={false} allowDecimals={false}/>
                        <Tooltip contentStyle={{ backgroundColor: '#fff', border: '1px solid #e5e7eb', borderRadius: '8px' }} formatter={v => [v, 'New Users']}/>
                        <Area type="monotone" dataKey="users" stroke="#6366f1" strokeWidth={2} fillOpacity={1} fill="url(#growthGrad)"/>
                      </AreaChart>
                    </ResponsiveContainer>
                  </div>
                </div>

                {/* Course Performance Table */}
                <div className="bg-white rounded-xl border border-gray-200 shadow-sm overflow-hidden">
                  <div className="p-6 border-b border-gray-100"><h3 className="font-bold text-gray-900">Course Performance</h3></div>
                  <div className="overflow-x-auto">
                    <table className="w-full text-left min-w-[700px]">
                      <thead className="bg-gray-50 text-gray-500 text-xs uppercase font-bold tracking-wider">
                        <tr><th className="px-6 py-3">Course</th><th className="px-6 py-3">Enrolled</th><th className="px-6 py-3">Started</th><th className="px-6 py-3">Completed</th><th className="px-6 py-3">Completion Rate</th><th className="px-6 py-3">Revenue</th></tr>
                      </thead>
                      <tbody className="divide-y divide-gray-100 text-sm">
                        {analytics.course_performance.map((c, i) => (
                          <tr key={i} className="hover:bg-gray-50 transition">
                            <td className="px-6 py-4 font-medium text-gray-900">{c.title}</td>
                            <td className="px-6 py-4 text-gray-700">{c.enrolled}</td>
                            <td className="px-6 py-4 text-gray-700">{c.started} <span className="text-gray-400 text-xs">({c.start_rate}%)</span></td>
                            <td className="px-6 py-4 text-gray-700">{c.completed}</td>
                            <td className="px-6 py-4"><div className="flex items-center gap-2"><div className="w-24 bg-gray-100 rounded-full h-2"><div className="bg-green-500 h-2 rounded-full" style={{ width: `${c.completion_rate}%` }}></div></div><span className="text-xs font-bold text-gray-600">{c.completion_rate}%</span></div></td>
                            <td className="px-6 py-4 font-bold text-green-600">${c.revenue.toFixed(2)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>

                {/* Reset Test Data */}
                <div className="bg-white p-6 rounded-xl border border-red-100 shadow-sm">
                  <h3 className="font-bold text-red-600 mb-2 flex items-center gap-2"><AlertTriangle size={18}/> Clear Test Data</h3>
                  <p className="text-sm text-gray-500 mb-4">Remove test enrollments and users created before your official launch date. This is permanent and cannot be undone.</p>
                  <div className="flex flex-col sm:flex-row gap-3 items-start sm:items-center">
                    <div>
                      <label className="text-xs font-bold text-gray-500 mb-1 block">Cutoff Date (delete data before this date)</label>
                      <input type="date" value={resetDate} onChange={e => setResetDate(e.target.value)} className="border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:border-red-500"/>
                    </div>
                    <div>
                      <label className="text-xs font-bold text-gray-500 mb-1 block">Type DELETE to confirm</label>
                      <input value={resetConfirm} onChange={e => setResetConfirm(e.target.value)} placeholder="DELETE" className="border border-gray-300 rounded-lg px-3 py-2 text-sm w-32 focus:outline-none focus:border-red-500"/>
                    </div>
                    <button onClick={handleResetTestData} disabled={resetLoading || !resetDate || resetConfirm !== 'DELETE'} className="mt-4 sm:mt-5 px-5 py-2 bg-red-600 text-white text-sm font-bold rounded-lg hover:bg-red-700 disabled:opacity-50 transition">
                      {resetLoading ? 'Clearing...' : 'Clear Test Data'}
                    </button>
                  </div>
                </div>
              </>
            )}
          </div>
        )}

      </div>

      {/* --- MODALS (Unchanged logic, just wrapped properly) --- */}
      {/* BAN MODAL (Light) */}
      {isBanModalOpen && selectedUser && (
        <div className="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4 backdrop-blur-sm">
            <div className="bg-white p-6 rounded-xl max-w-sm w-full border border-gray-200 shadow-2xl">
                <h3 className="text-xl font-bold mb-4 text-gray-900">Ban User</h3>
                <div className="mb-4">
                    <label className="text-sm text-gray-600 font-bold">Duration (Days)</label>
                    <input type="number" value={banDuration} onChange={(e) => setBanDuration(e.target.value)} className="w-full bg-white border border-gray-300 p-2 rounded mt-1 text-gray-900 focus:outline-none focus:border-red-600"/>
                </div>
                <button onClick={handleConfirmBan} className="bg-red-600 w-full py-2 rounded font-bold text-white hover:bg-red-700 transition">Confirm Ban</button>
                <button onClick={() => setIsBanModalOpen(false)} className="mt-2 w-full py-2 text-gray-500 hover:text-black font-medium transition">Cancel</button>
            </div>
        </div>
      )}

      {/* GRANT COURSE ACCESS MODAL (Light) */}
      {isGrantAccessModalOpen && selectedUser && (
        <div className="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4 backdrop-blur-sm">
            <div className="bg-white p-6 rounded-xl max-w-sm w-full border border-gray-200 shadow-2xl">
                <h3 className="text-xl font-bold mb-1 text-gray-900">Grant Course Access</h3>
                <p className="text-sm text-gray-500 mb-4">For {selectedUser.name} ({selectedUser.email})</p>
                <div className="mb-4">
                    <label className="text-sm text-gray-600 font-bold">Course</label>
                    <select value={grantAccessCourseId} onChange={(e) => setGrantAccessCourseId(e.target.value)} className="w-full bg-white border border-gray-300 p-2 rounded mt-1 text-gray-900 focus:outline-none focus:border-red-600">
                      <option value="">Select a course...</option>
                      {courses.map(c => (<option key={c.id} value={c.id}>{c.title}</option>))}
                    </select>
                </div>
                <div className="mb-4">
                    <label className="text-sm text-gray-600 font-bold">Payment received (optional)</label>
                    <input type="number" min="0" step="0.01" value={grantAmount} onChange={(e) => setGrantAmount(e.target.value)} placeholder="Leave empty for a free grant" className="w-full bg-white border border-gray-300 p-2 rounded mt-1 text-gray-900 focus:outline-none focus:border-red-600"/>
                    <p className="text-xs text-gray-400 mt-1">Only fill this if the customer really paid (e.g. paid but never got unlocked). It is then counted as revenue.</p>
                </div>
                <button onClick={handleConfirmGrantAccess} className="bg-green-600 w-full py-2 rounded font-bold text-white hover:bg-green-700 transition">Grant Access</button>
                <button onClick={() => setIsGrantAccessModalOpen(false)} className="mt-2 w-full py-2 text-gray-500 hover:text-black font-medium transition">Cancel</button>
            </div>
        </div>
      )}

      {/* CLOSE TICKET MODAL (Light) */}
      {isCloseTicketModalOpen && (
        <div className="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4 backdrop-blur-sm">
            <div className="bg-white p-6 rounded-xl max-w-sm w-full border border-gray-200 shadow-2xl">
                <div className="flex flex-col items-center text-center mb-4">
                    <div className="p-3 bg-yellow-50 rounded-full text-yellow-600 mb-3"><HelpCircle size={32} /></div>
                    <h3 className="text-xl font-bold text-gray-900">Pending Action</h3>
                    <p className="text-gray-600 text-sm mt-2">Have you replied to this user via email?</p>
                </div>
                <div className="flex gap-3">
                    <button onClick={() => setIsCloseTicketModalOpen(false)} className="flex-1 py-2.5 border border-gray-300 rounded-lg text-gray-600 font-bold hover:bg-gray-100">No, Cancel</button>
                    <button onClick={confirmCloseTicket} className="flex-1 py-2.5 bg-green-600 hover:bg-green-700 text-white rounded-lg font-bold">Yes, Close Ticket</button>
                </div>
            </div>
        </div>
      )}

      {/* COURSE MODAL (Light) */}
      {(isModalOpen || isEditModalOpen) && (
          <div className="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4 backdrop-blur-sm">
              <div className="bg-white p-6 rounded-xl max-w-4xl w-full h-[90vh] overflow-y-auto border border-gray-200 shadow-2xl">
                  <div className="flex justify-between items-center mb-6 border-b border-gray-100 pb-4">
                      <h2 className="text-xl font-bold text-gray-900 flex items-center gap-2">{isEditModalOpen ? "Edit Course" : "Create New Course"}</h2>
                      <button onClick={() => { setIsModalOpen(false); setIsEditModalOpen(false); }} className="text-gray-400 hover:text-red-600 transition"><X size={24} /></button>
                  </div>
                  <div className="space-y-4">
                      <div className="grid grid-cols-2 gap-4">
                        <input className="w-full bg-white border border-gray-300 p-3 rounded text-gray-900 focus:border-red-600 outline-none transition" placeholder="Title" value={isEditModalOpen ? editingCourse.title : newCourse.title} onChange={e => isEditModalOpen ? setEditingCourse({...editingCourse, title: e.target.value}) : setNewCourse({...newCourse, title: e.target.value})}/>
                        <select className="w-full bg-white border border-gray-300 p-3 rounded text-gray-900 focus:border-red-600 outline-none transition" value={isEditModalOpen ? editingCourse.category : newCourse.category} onChange={e => isEditModalOpen ? setEditingCourse({...editingCourse, category: e.target.value}) : setNewCourse({...newCourse, category: e.target.value})}><option>HR</option><option>Development</option><option>Marketing</option><option>Business</option></select>
                      </div>
                      <input className="w-full bg-white border border-gray-300 p-3 rounded text-gray-900 focus:border-red-600 outline-none transition" type="number" placeholder="Price" value={isEditModalOpen ? editingCourse.price : newCourse.price} onChange={e => isEditModalOpen ? setEditingCourse({...editingCourse, price: parseFloat(e.target.value)}) : setNewCourse({...newCourse, price: parseFloat(e.target.value)})}/>
                      <textarea className="w-full bg-white border border-gray-300 p-3 rounded text-gray-900 focus:border-red-600 outline-none transition" rows="3" placeholder="Description" value={isEditModalOpen ? editingCourse.description : newCourse.description} onChange={e => isEditModalOpen ? setEditingCourse({...editingCourse, description: e.target.value}) : setNewCourse({...newCourse, description: e.target.value})}/>
                      <div className="border-t border-gray-100 pt-6">
                          <div className="flex justify-between items-center mb-4">
                            <h4 className="font-bold text-gray-700 uppercase text-sm">Curriculum Builder</h4>
                            
                            {/* --- JSON UPLOAD BUTTON (NEW) --- */}
                            <div className="flex gap-2">
                                <label className="cursor-pointer text-xs bg-gray-800 hover:bg-black text-white px-3 py-1.5 rounded flex items-center gap-1 font-bold transition">
                                    <FileJson size={14}/> {isEditModalOpen ? 'Replace curriculum from JSON' : 'Upload JSON'}
                                    <input type="file" className="hidden" accept=".json" onChange={isEditModalOpen ? handleEditJsonUpload : handleJsonUpload} />
                                </label>
                                <button onClick={() => handleAddModule(isEditModalOpen)} className="text-xs bg-blue-600 hover:bg-blue-700 text-white px-3 py-1.5 rounded flex items-center gap-1 font-bold"><Plus size={14}/> Add Module</button>
                            </div>
                          </div>
                          {isEditModalOpen && uploadedCurriculum && (
                              <div className="mb-4 p-4 rounded-lg border border-yellow-300 bg-yellow-50 text-sm text-yellow-900">
                                  <p className="font-bold mb-1">Curriculum loaded from {uploadedCurriculum.filename}: {uploadedCurriculum.modules} modules, {uploadedCurriculum.lessons} lessons.</p>
                                  <p className="mb-3">Nothing changes until you press <b>Save</b>. Saving replaces the whole live curriculum. Learners who already finished keep their certificate. For learners still in the course:</p>
                                  <label className="flex items-start gap-2 mb-1.5 cursor-pointer"><input type="radio" name="lm" className="mt-1" checked={learnerMode === 'clamp'} onChange={() => setLearnerMode('clamp')} /><span><b>Keep them where they are</b> (if that lesson no longer exists, move them to the nearest one)</span></label>
                                  <label className="flex items-start gap-2 cursor-pointer"><input type="radio" name="lm" className="mt-1" checked={learnerMode === 'reset'} onChange={() => setLearnerMode('reset')} /><span><b>Restart them from lesson 1</b> (they see the new course from the beginning)</span></label>
                              </div>
                          )}
                          {(isEditModalOpen ? editingCourse.modules : newCourse.modules).map((mod, i) => (
                              <div key={i} className="mb-4 p-4 bg-gray-50 rounded border border-gray-200">
                                  <div className="flex gap-2 mb-2"><input className="bg-transparent font-bold flex-1 text-gray-900" value={mod.title} onChange={e => handleModuleTitleChange(i, e.target.value, isEditModalOpen)} placeholder="Module Title" /><button onClick={() => handleAddLesson(i, isEditModalOpen)} className="text-xs text-green-600 hover:text-green-700 font-bold">+ Lesson</button></div>
                                  <div className="pl-4 border-l-2 border-gray-300 space-y-2">{mod.lessons.map((les, j) => <input key={j} className="w-full text-sm p-1 bg-white border border-gray-300 rounded text-gray-900" value={les.title} onChange={e => handleLessonTitleChange(i, j, e.target.value, isEditModalOpen)} placeholder="Lesson Title"/>)}</div>
                              </div>
                          ))}
                      </div>
                  </div>
                  <div className="pt-6 border-t border-gray-100 flex justify-end gap-3 mt-6">
                      <button onClick={() => { setIsModalOpen(false); setIsEditModalOpen(false); }} className="px-6 py-3 border border-gray-300 rounded font-bold text-gray-600">Cancel</button>
                      <button onClick={isEditModalOpen ? handleUpdateCourse : handleSaveCourse} className="px-6 py-3 bg-red-600 text-white rounded font-bold">Save</button>
                  </div>
              </div>
          </div>
      )}

      {footprintUserId && <FootprintModal userId={footprintUserId} onClose={() => setFootprintUserId(null)} />}
    </div>
  );
};

export default AdminDashboard;