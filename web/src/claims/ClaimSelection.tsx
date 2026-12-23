import { Check } from "lucide-react";
import type { Project, ResumeClaim } from "./models";

export default function ClaimSelection({ claims, picked, projects, maxClaims, onPick, onChange, onProjects, onAddProject }: {
  claims: ResumeClaim[]; picked: string[]; projects: Project[]; maxClaims: number;
  onPick: (ids: string[]) => void; onChange: (claims: ResumeClaim[]) => void; onAddProject: () => void;
  onProjects: (projects: Project[]) => void;
}) {
  const change = (id: string, values: Partial<ResumeClaim>) => onChange(claims.map(c => c.id === id ? { ...c, ...values } : c));
  return <div className="space-y-5">
    {([['experience', 'Experience'], ['project', 'Projects'], ['other', 'Other / confirm section']] as const).map(([section, label]) => {
      const group = claims.filter(c => c.section === section);
      if (!group.length) return null;
      return <section key={section} aria-label={`${label} claims`}>
        <h3 className="mb-2 text-sm font-semibold">{label}</h3>
        <div className="space-y-2">{group.map(claim => {
          const on = picked.includes(claim.id);
          return <div key={claim.id} className={`rounded-md border p-3 ${on ? 'border-accent/50 bg-accent/5' : 'border-line text-muted'}`}>
            <button aria-pressed={on} onClick={() => onPick(on ? picked.filter(id => id !== claim.id) : picked.length < maxClaims ? [...picked, claim.id] : picked)}
              className="flex w-full items-start gap-3 text-left text-sm">
              <span className={`mt-0.5 grid h-4 w-4 shrink-0 place-items-center rounded border ${on ? 'border-accent bg-accent text-page' : 'border-line'}`}>
                {on && <Check size={11} strokeWidth={3} />}</span><span>{claim.text}</span>
            </button>
            <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
              <label className="flex items-center gap-2">Section
                <select aria-label={`Section for ${claim.id}`} className="rounded border border-line bg-page px-2 py-1"
                  value={claim.section} onChange={e => change(claim.id, { section: e.target.value as ResumeClaim['section'], project_id: null })}>
                  <option value="experience">Experience</option><option value="project">Project</option><option value="other">Other</option>
                </select>
              </label>
              {claim.section === 'project' && <label className="flex items-center gap-2">Project
                <select aria-label={`Project for ${claim.id}`} className="max-w-64 rounded border border-line bg-page px-2 py-1"
                  value={claim.project_id ?? ''} onChange={e => change(claim.id, { project_id: e.target.value || null })}>
                  <option value="">Choose a project</option>{projects.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
                </select>
              </label>}
              {claim.section === 'experience' && <span className="text-muted">Interview evidence only · company code is not checked</span>}
            </div>
          </div>;
        })}</div>
      </section>;
    })}
    {projects.length > 0 && <div className="space-y-2"><p className="text-xs font-medium">Project names</p>
      {projects.map(project => <input key={project.id} aria-label={`Name for ${project.id}`} className="field" maxLength={120}
        value={project.name} onChange={e => onProjects(projects.map(p => p.id === project.id ? { ...p, name: e.target.value } : p))} />)}
    </div>}
    {projects.length < 16 && <button className="btn-ghost text-xs" onClick={onAddProject}>Add project</button>}
  </div>;
}
