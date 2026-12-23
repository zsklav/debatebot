import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import ClaimSelection from "./ClaimSelection";
import ProjectMapping from "./ProjectMapping";
import { CodeCoverage } from "./ClaimsPage";
import { codeCounts, type CodeResult, type ResumeClaim } from "./models";

afterEach(cleanup);
const projects = [{ id: 'project_a', name: 'Project Alpha', repo: 'https://github.com/example/alpha' },
  { id: 'project_b', name: 'Project Beta', repo: null }];
const claims: ResumeClaim[] = [
  { id: 'claim_1', text: 'Built a Redis cache at Example Company.', section: 'experience', project_id: null },
  { id: 'claim_2', text: 'Developed a product API in Project Alpha.', section: 'project', project_id: 'project_a' },
];

describe('Project-scoped claim checks', () => {
  it('separates sections and lets a user correct the section/project without changing claim wording', () => {
    function Selection() {
      const [items, setItems] = useState(claims);
      const [picked, setPicked] = useState(claims.map(c => c.id));
      return <ClaimSelection claims={items} picked={picked} projects={projects} maxClaims={8}
        onPick={setPicked} onChange={setItems} onProjects={() => {}} onAddProject={() => {}} />;
    }
    render(<Selection />);
    expect(within(screen.getByRole('region', { name: 'Experience claims' })).getByText(claims[0].text)).toBeTruthy();
    expect(within(screen.getByRole('region', { name: 'Projects claims' })).getByText(claims[1].text)).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Section for claim_1'), { target: { value: 'project' } });
    fireEvent.change(screen.getByLabelText('Project for claim_1'), { target: { value: 'project_b' } });
    expect((screen.getByLabelText('Project for claim_1') as HTMLSelectElement).value).toBe('project_b');
    expect(screen.queryByRole('region', { name: 'Experience claims' })).toBeNull();
    expect(screen.getByText(claims[0].text)).toBeTruthy();
  });

  it('changes a repository only for the chosen project and allows skipping it', () => {
    const changed = vi.fn();
    render(<ProjectMapping projects={projects} claims={[...claims,
      { id: 'claim_3', text: 'Implemented a worker in Project Beta.', section: 'project', project_id: 'project_b' }]}
      repos={['https://github.com/example/alpha', 'https://github.com/example/beta']} onChange={changed} />);
    fireEvent.change(screen.getByLabelText('Repository for project_b'), { target: { value: 'https://github.com/example/beta' } });
    const updated = changed.mock.calls[0][0];
    expect(updated[0]).toEqual(projects[0]);
    expect(updated[1].repo).toBe('https://github.com/example/beta');
    fireEvent.change(screen.getByLabelText('Repository for project_a'), { target: { value: '' } });
    expect(changed.mock.calls[1][0][0].repo).toBeNull();
  });

  it('counts only checked claims, including checked misses, and excludes experience/unmapped claims', () => {
    const code: CodeResult = { repos: [], links: [], demo: false, claims: [
      { claim: 'Company claim', claim_id: 'claim_1', section: 'experience', status: 'not_checked', checked: false },
      { claim: 'Project claim', claim_id: 'claim_2', status: 'in_code', checked: true },
      { claim: 'Missing code', claim_id: 'claim_3', status: 'not_found', checked: true },
      { claim: 'Unmapped project', claim_id: 'claim_4', status: 'not_checked', checked: false },
    ] };
    const texts = code.claims.map(c => c.claim);
    render(<CodeCoverage code={code} claims={texts} />);
    expect(screen.getByText('1', { exact: false }).textContent).toContain('1/2');
    expect(screen.getByText('2 claims excluded from code score')).toBeTruthy();
    expect(codeCounts(code, texts)).toEqual({ found: 1, total: 2 });
  });

  it('shows Not checked instead of a zero score when no repository was searched', () => {
    const code: CodeResult = { repos: [], links: [], demo: false,
      claims: [{ claim: 'Company claim', section: 'experience', status: 'not_checked', checked: false }] };
    const { container } = render(<CodeCoverage code={code} claims={['Company claim']} />);
    expect(container.textContent).toContain('Not checked');
    expect(container.textContent).not.toMatch(/0\/0|0\/1|NaN/);
  });
});
