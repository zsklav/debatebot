import type { Project, ResumeClaim } from "./models";

export default function ProjectMapping({ projects, claims, repos, onChange }: {
  projects: Project[]; claims: ResumeClaim[]; repos: string[]; onChange: (projects: Project[]) => void;
}) {
  const used = projects.filter(p => claims.some(c => c.section === 'project' && c.project_id === p.id));
  const change = (id: string, values: Partial<Project>) => onChange(projects.map(p => p.id === id ? { ...p, ...values } : p));
  return <div className="space-y-4">
    <p className="text-sm text-muted">Confirm the repository for each project. Only its own mapped repository will be searched.</p>
    {used.map(project => <div key={project.id} className="space-y-3 rounded-md border border-line p-4">
      <label className="block text-xs text-muted">Project name
        <input aria-label={`Name for ${project.id}`} maxLength={120} className="field mt-1" value={project.name}
          onChange={e => change(project.id, { name: e.target.value })} />
      </label>
      <label className="block text-xs text-muted">GitHub repository
        <select aria-label={`Repository for ${project.id}`} value={project.repo ?? ''} className="field mt-1 bg-page"
          onChange={e => change(project.id, { repo: e.target.value || null })}>
          <option value="">No repository provided — skip code check</option>
          {[...new Set([...repos, ...(project.repo ? [project.repo] : [])])].map(repo => <option key={repo} value={repo}>{repo.replace('https://github.com/', '')}</option>)}
        </select>
      </label>
      <p className="text-xs text-muted">{claims.filter(c => c.project_id === project.id).length} selected claims</p>
    </div>)}
    {!used.length && <p className="text-sm text-muted">No selected claims have a project assigned. You can assign one on the Claims step.</p>}
    <p className="text-xs text-muted">Experience claims and projects without a repository are excluded from the code score.</p>
  </div>;
}
