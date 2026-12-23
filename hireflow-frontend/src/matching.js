const ALIASES = {
  javascript: ['js'], react: ['react.js', 'reactjs'], 'node.js': ['nodejs'],
  'django rest framework': ['drf'], mysql: ['my sql'], 'rest api': ['rest apis', 'restful api'],
};

export const parseSkills = (s) =>
  [...new Set(s.split(',').map((x) => x.trim().toLowerCase()).filter(Boolean))];

const escape = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

function evidence(skill, lines) {
  const terms = [skill, ...(ALIASES[skill] || [])].map(escape).join('|');
  // Whole-term match, so "java" does not match "javascript" and "c" does not match "c++".
  const re = new RegExp(`(^|[^a-z0-9+#])(${terms})(?![a-z0-9+#])`, 'i');
  return lines.find((l) => re.test(l)) || null;
}

// Score = matched required skills / all required skills x 100 (equal weights).
export function match(job, resumeText) {
  const lines = resumeText.split(/\n+/).map((l) => l.trim()).filter(Boolean);
  const rows = [
    ...job.required.map((skill) => ({ skill, type: 'Required' })),
    ...job.preferred.map((skill) => ({ skill, type: 'Preferred' })),
  ].map((r) => ({ ...r, evidence: evidence(r.skill, lines) }));
  const req = rows.filter((r) => r.type === 'Required');
  const score = req.length ? Math.round((req.filter((r) => r.evidence).length / req.length) * 100) : 0;
  return { rows, score };
}
