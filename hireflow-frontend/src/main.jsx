import React from 'react';
import ReactDOM from 'react-dom/client';
import { HashRouter, Routes, Route, NavLink, useNavigate } from 'react-router-dom';
import 'bootstrap/dist/css/bootstrap.min.css';
import './styles.css';
import { StoreProvider, useStore } from './store';
import { Launch, JobsBrowse, Apply, Recruiter } from './Pages';
import { AdminRecruiters, Login, MyApplications, Register, RequireAuth } from './AuthPages';
import { AdminDuplicates, CandidateProfile, CsvIntake } from './IntakePages';
import HR from './HR';
import PipelinePage from './PipelinePage';
import ApprovalsPage from './ApprovalsPage';
import DashboardPage from './DashboardPage';
import CampaignsPage from './CampaignsPage';

function TopBar() {
  const { user, logout } = useStore();
  const navigate = useNavigate();

  const onLogout = () => {
    logout();
    navigate('/login');
  };

  return (
    <nav className="topbar align-items-center">
      <NavLink to="/" className="brand">HireFlow</NavLink>
      {!user && (
        <>
          <NavLink to="/login">Login</NavLink>
          <NavLink to="/register">Register</NavLink>
        </>
      )}
      {user?.role === 'CANDIDATE' && (
        <>
          <NavLink to="/jobs">Jobs</NavLink>
          <NavLink to="/profile">Profile</NavLink>
          <NavLink to="/apply">Apply</NavLink>
          <NavLink to="/my-applications">My applications</NavLink>
        </>
      )}
      {(user?.role === 'RECRUITER' || user?.role === 'ADMIN') && (
        <>
          <NavLink to="/dashboard">Dashboard</NavLink>
          <NavLink to="/recruiter">Post a job</NavLink>
          <NavLink to="/hr">HR review</NavLink>
          <NavLink to="/pipeline">Pipeline</NavLink>
          <NavLink to="/approvals">Approvals</NavLink>
          <NavLink to="/campaigns">Campaigns</NavLink>
          <NavLink to="/intake">CSV import</NavLink>
        </>
      )}
      {user?.role === 'ADMIN' && (
        <>
          <NavLink to="/admin/recruiters">Recruiters</NavLink>
          <NavLink to="/admin/duplicates">Duplicates</NavLink>
        </>
      )}
      {user && (
        <div className="d-flex align-items-center gap-2 ms-auto">
          <span className="topbar-user">{user.email} <span className="badge text-bg-light text-dark">{user.role}</span></span>
          <button type="button" className="btn btn-outline-light btn-sm" onClick={onLogout}>Logout</button>
        </div>
      )}
    </nav>
  );
}

ReactDOM.createRoot(document.getElementById('root')).render(
  <StoreProvider>
    <HashRouter>
      <TopBar />
      <main className="container py-4">
        <Routes>
          <Route path="/" element={<Launch />} />
          <Route path="/login" element={<Login />} />
          <Route path="/register" element={<Register />} />
          <Route path="/jobs" element={<RequireAuth roles={['CANDIDATE']}><JobsBrowse /></RequireAuth>} />
          <Route path="/profile" element={<RequireAuth roles={['CANDIDATE']}><CandidateProfile /></RequireAuth>} />
          <Route path="/apply" element={<RequireAuth roles={['CANDIDATE']}><Apply /></RequireAuth>} />
          <Route path="/my-applications" element={<RequireAuth roles={['CANDIDATE']}><MyApplications /></RequireAuth>} />
          <Route path="/dashboard" element={<RequireAuth roles={['RECRUITER', 'ADMIN']}><DashboardPage /></RequireAuth>} />
          <Route path="/recruiter" element={<RequireAuth roles={['RECRUITER', 'ADMIN']}><Recruiter /></RequireAuth>} />
          <Route path="/hr" element={<RequireAuth roles={['RECRUITER', 'ADMIN']}><HR /></RequireAuth>} />
          <Route path="/pipeline" element={<RequireAuth roles={['RECRUITER', 'ADMIN']}><PipelinePage /></RequireAuth>} />
          <Route path="/approvals" element={<RequireAuth roles={['RECRUITER', 'ADMIN']}><ApprovalsPage /></RequireAuth>} />
          <Route path="/campaigns" element={<RequireAuth roles={['RECRUITER', 'ADMIN']}><CampaignsPage /></RequireAuth>} />
          <Route path="/intake" element={<RequireAuth roles={['RECRUITER', 'ADMIN']}><CsvIntake /></RequireAuth>} />
          <Route path="/admin/recruiters" element={<RequireAuth roles={['ADMIN']}><AdminRecruiters /></RequireAuth>} />
          <Route path="/admin/duplicates" element={<RequireAuth roles={['ADMIN']}><AdminDuplicates /></RequireAuth>} />
        </Routes>
      </main>
    </HashRouter>
  </StoreProvider>
);
