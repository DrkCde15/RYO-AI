import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
} from "react";
import type { ApiClient } from "../api/client";
import { errorMessage } from "../api/client";
import type {
  WorkflowCreateRequest,
  WorkflowResponse,
  WorkflowRunResponse,
  WorkflowStepDefinition,
  WorkflowValidationResponse,
} from "../api/types";

interface WorkflowBuilderViewProps {
  client: ApiClient | null;
}

interface DragState {
  stepId: string;
  originX: number;
  originY: number;
  pointerX: number;
  pointerY: number;
}

const NODE_WIDTH = 200;
const NODE_HEIGHT = 92;

function defaultPosition(index: number) {
  return {
    x: 40 + (index % 3) * 230,
    y: 40 + Math.floor(index / 3) * 150,
  };
}

function normalizeSteps(
  rawSteps: WorkflowStepDefinition[] | undefined,
): WorkflowStepDefinition[] {
  return (rawSteps ?? []).map((step, index) => ({
    id: step.id,
    name: step.name,
    step_type: step.step_type ?? "tool",
    tool_name: step.tool_name ?? "",
    args: step.args ?? {},
    depends_on: step.depends_on ?? [],
    condition: step.condition ?? "",
    max_retries: step.max_retries ?? 0,
    timeout: step.timeout ?? 60,
    position: step.position ?? defaultPosition(index),
  }));
}

function round(value: number): number {
  return Math.round(value * 100) / 100;
}

export function WorkflowBuilderView({ client }: WorkflowBuilderViewProps) {
  const [workflows, setWorkflows] = useState<WorkflowResponse[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [steps, setSteps] = useState<WorkflowStepDefinition[]>([]);
  const [selectedStepId, setSelectedStepId] = useState<string | null>(null);
  const [argsText, setArgsText] = useState("{}");
  const [argsError, setArgsError] = useState("");
  const [validation, setValidation] =
    useState<WorkflowValidationResponse | null>(null);
  const [lastRun, setLastRun] = useState<WorkflowRunResponse | null>(null);
  const [runs, setRuns] = useState<WorkflowRunResponse[]>([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [draggingId, setDraggingId] = useState<string | null>(null);
  const dragRef = useRef<DragState | null>(null);

  const selectedStep =
    steps.find((step) => step.id === selectedStepId) ?? null;

  function applyWorkflow(workflow: WorkflowResponse) {
    const normalized = normalizeSteps(workflow.steps);
    setSelectedId(workflow.id);
    setName(workflow.name);
    setDescription(workflow.description ?? "");
    setSteps(normalized);
    setValidation(null);
    setLastRun(null);
    setArgsError("");
    if (normalized.length > 0) {
      setSelectedStepId(normalized[0].id);
      setArgsText(JSON.stringify(normalized[0].args ?? {}, null, 2));
    } else {
      setSelectedStepId(null);
      setArgsText("{}");
    }
  }

  useEffect(() => {
    let cancelled = false;
    async function init() {
      if (!client) {
        setError("não conectado ao backend");
        return;
      }
      try {
        const list = await client.listWorkflows();
        if (cancelled) return;
        setWorkflows(list);
        if (list.length > 0) {
          const workflow = list[0];
          applyWorkflow(workflow);
          const history = await client
            .listWorkflowRuns(workflow.id)
            .catch(() => [] as WorkflowRunResponse[]);
          if (!cancelled) setRuns(history);
        }
      } catch (err) {
        if (!cancelled) setError(errorMessage(err));
      }
    }
    void init();
    return () => {
      cancelled = true;
    };
  }, [client]);

  useEffect(() => {
    if (!draggingId) return;
    function handleMove(event: PointerEvent) {
      const current = dragRef.current;
      if (!current) return;
      const dx = event.clientX - current.pointerX;
      const dy = event.clientY - current.pointerY;
      setSteps((prev) =>
        prev.map((step) =>
          step.id === current.stepId
            ? {
                ...step,
                position: {
                  x: Math.max(0, round(current.originX + dx)),
                  y: Math.max(0, round(current.originY + dy)),
                },
              }
            : step,
        ),
      );
    }
    function handleUp() {
      dragRef.current = null;
      setDraggingId(null);
    }
    window.addEventListener("pointermove", handleMove);
    window.addEventListener("pointerup", handleUp);
    return () => {
      window.removeEventListener("pointermove", handleMove);
      window.removeEventListener("pointerup", handleUp);
    };
  }, [draggingId]);

  const edges = useMemo(() => {
    const byId = new Map(steps.map((step) => [step.id, step]));
    const list: Array<{
      key: string;
      x1: number;
      y1: number;
      x2: number;
      y2: number;
    }> = [];
    for (const step of steps) {
      const position = step.position ?? { x: 0, y: 0 };
      for (const depId of step.depends_on ?? []) {
        const dependency = byId.get(depId);
        if (!dependency) continue;
        const depPosition = dependency.position ?? { x: 0, y: 0 };
        list.push({
          key: `${depId}->${step.id}`,
          x1: depPosition.x + NODE_WIDTH,
          y1: depPosition.y + NODE_HEIGHT / 2,
          x2: position.x,
          y2: position.y + NODE_HEIGHT / 2,
        });
      }
    }
    return list;
  }, [steps]);

  function selectStep(stepId: string) {
    setSelectedStepId(stepId);
    const step = steps.find((item) => item.id === stepId);
    if (!step) return;
    setArgsText(JSON.stringify(step.args ?? {}, null, 2));
    setArgsError("");
  }

  function updateStep(stepId: string, patch: Partial<WorkflowStepDefinition>) {
    setSteps((prev) =>
      prev.map((step) => (step.id === stepId ? { ...step, ...patch } : step)),
    );
  }

  function renameStep(oldId: string, newId: string) {
    setSteps((prev) =>
      prev.map((step) => {
        if (step.id === oldId) return { ...step, id: newId };
        const depends = step.depends_on ?? [];
        if (oldId !== newId && depends.includes(oldId)) {
          return {
            ...step,
            depends_on: depends.map((dep) => (dep === oldId ? newId : dep)),
          };
        }
        return step;
      }),
    );
    setSelectedStepId((prev) => (prev === oldId ? newId : prev));
  }

  function toggleDependency(stepId: string, dependencyId: string, checked: boolean) {
    setSteps((prev) =>
      prev.map((step) => {
        if (step.id !== stepId) return step;
        const depends = step.depends_on ?? [];
        const next = checked
          ? Array.from(new Set([...depends, dependencyId]))
          : depends.filter((dep) => dep !== dependencyId);
        return { ...step, depends_on: next };
      }),
    );
  }

  function handleArgsChange(value: string) {
    setArgsText(value);
    if (!selectedStep) return;
    try {
      const parsed: unknown = JSON.parse(value);
      if (
        parsed === null ||
        typeof parsed !== "object" ||
        Array.isArray(parsed)
      ) {
        setArgsError("Argumentos devem ser um objeto JSON.");
        return;
      }
      setArgsError("");
      updateStep(selectedStep.id, { args: parsed as Record<string, unknown> });
    } catch {
      setArgsError("JSON inválido.");
    }
  }

  function addStep() {
    const index = steps.length;
    const existing = new Set(steps.map((step) => step.id));
    let suffix = index + 1;
    let id = `passo-${suffix}`;
    while (existing.has(id)) {
      suffix += 1;
      id = `passo-${suffix}`;
    }
    const step: WorkflowStepDefinition = {
      id,
      name: `Passo ${index + 1}`,
      step_type: "tool",
      tool_name: "",
      args: {},
      depends_on: [],
      condition: "",
      max_retries: 0,
      timeout: 60,
      position: defaultPosition(index),
    };
    setSteps((prev) => [...prev, step]);
    setSelectedStepId(id);
    setArgsText("{}");
    setArgsError("");
  }

  function removeStep(stepId: string) {
    const remaining = steps
      .filter((step) => step.id !== stepId)
      .map((step) => ({
        ...step,
        depends_on: (step.depends_on ?? []).filter((dep) => dep !== stepId),
      }));
    setSteps(remaining);
    if (selectedStepId === stepId) {
      const next = remaining[0] ?? null;
      setSelectedStepId(next ? next.id : null);
      setArgsText(next ? JSON.stringify(next.args ?? {}, null, 2) : "{}");
      setArgsError("");
    }
  }

  function handleNodePointerDown(
    event: ReactPointerEvent<HTMLDivElement>,
    step: WorkflowStepDefinition,
  ) {
    if (event.button !== 0) return;
    event.preventDefault();
    selectStep(step.id);
    const position = step.position ?? { x: 0, y: 0 };
    dragRef.current = {
      stepId: step.id,
      originX: position.x,
      originY: position.y,
      pointerX: event.clientX,
      pointerY: event.clientY,
    };
    setDraggingId(step.id);
  }

  function newWorkflow() {
    setSelectedId(null);
    setName("");
    setDescription("");
    setSteps([]);
    setSelectedStepId(null);
    setArgsText("{}");
    setArgsError("");
    setValidation(null);
    setLastRun(null);
    setRuns([]);
    setError("");
    setNotice("");
  }

  async function openWorkflow(workflow: WorkflowResponse) {
    applyWorkflow(workflow);
    setError("");
    setNotice("");
    if (!client) return;
    try {
      const history = await client.listWorkflowRuns(workflow.id);
      setRuns(history);
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  function stepsForSubmit(): WorkflowStepDefinition[] {
    return steps.map((step, index) => ({
      id: step.id.trim(),
      name: step.name.trim(),
      step_type: step.step_type,
      tool_name: step.tool_name.trim(),
      args: step.args ?? {},
      depends_on: (step.depends_on ?? []).filter(Boolean),
      condition: step.condition ?? "",
      max_retries: Number(step.max_retries ?? 0),
      timeout: Number(step.timeout ?? 60),
      position: step.position ?? defaultPosition(index),
    }));
  }

  async function validate() {
    if (!client) return;
    if (argsError) {
      setError("Corrija os argumentos JSON antes de validar.");
      return;
    }
    setBusy("validate");
    setError("");
    setNotice("");
    try {
      const response = await client.validateWorkflow({
        name: name.trim() || "workflow",
        description,
        steps: stepsForSubmit(),
      });
      setValidation(response);
      setNotice(
        response.valid
          ? "Workflow válido."
          : "Workflow com erros de validação.",
      );
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function save() {
    if (!client) return;
    if (argsError) {
      setError("Corrija os argumentos JSON antes de salvar.");
      return;
    }
    setBusy("save");
    setError("");
    setNotice("");
    try {
      const payload: WorkflowCreateRequest = {
        name: name.trim(),
        description,
        steps: stepsForSubmit(),
      };
      const saved = selectedId
        ? await client.updateWorkflow(selectedId, payload)
        : await client.createWorkflow(payload);
      const normalized = normalizeSteps(saved.steps);
      setWorkflows((prev) => {
        const exists = prev.some((item) => item.id === saved.id);
        return exists
          ? prev.map((item) => (item.id === saved.id ? saved : item))
          : [...prev, saved];
      });
      setSelectedId(saved.id);
      setName(saved.name);
      setDescription(saved.description ?? "");
      setSteps(normalized);
      if (selectedStepId && normalized.some((s) => s.id === selectedStepId)) {
        // mantém a seleção atual
      } else if (normalized.length > 0) {
        setSelectedStepId(normalized[0].id);
        setArgsText(JSON.stringify(normalized[0].args ?? {}, null, 2));
      } else {
        setSelectedStepId(null);
        setArgsText("{}");
      }
      setNotice(`Workflow salvo (v${saved.version}).`);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function execute() {
    if (!client) return;
    if (!selectedId) {
      setError("Salve o workflow antes de executar.");
      return;
    }
    setBusy("run");
    setError("");
    setNotice("");
    try {
      const result = await client.runWorkflow(selectedId);
      setLastRun(result);
      setNotice(`Execução ${result.status}.`);
      const history = await client.listWorkflowRuns(selectedId);
      setRuns(history);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function removeWorkflow() {
    if (!client || !selectedId) return;
    setBusy("delete");
    setError("");
    try {
      await client.deleteWorkflow(selectedId);
      setWorkflows((prev) => prev.filter((item) => item.id !== selectedId));
      newWorkflow();
      setNotice("Workflow removido.");
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  return (
    <main className="flex-1 overflow-y-auto p-6">
      <div className="mx-auto max-w-6xl space-y-4">
        <header className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 className="text-xl font-semibold">Workflow Builder</h2>
            <p className="mt-1 text-sm text-ryo-muted">
              Monte, conecte e execute fluxos com validação de DAG.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={newWorkflow}
              className="cursor-pointer rounded-md border border-ryo-border bg-ryo-bg px-3 py-1.5 text-sm text-ryo-text hover:border-ryo-accent"
            >
              Novo workflow
            </button>
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => void validate()}
              className="cursor-pointer rounded-md border border-ryo-border bg-ryo-bg px-3 py-1.5 text-sm text-ryo-text hover:border-ryo-accent disabled:cursor-not-allowed disabled:opacity-50"
            >
              Validar
            </button>
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => void save()}
              className="cursor-pointer rounded-md border-0 bg-ryo-accent px-3 py-1.5 text-sm font-bold text-[#0b1020] hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-50"
            >
              Salvar
            </button>
            <button
              type="button"
              disabled={busy !== null || !selectedId}
              onClick={() => void execute()}
              className="cursor-pointer rounded-md border border-emerald-700 bg-[#10261d] px-3 py-1.5 text-sm text-emerald-200 hover:border-emerald-400 disabled:cursor-not-allowed disabled:opacity-50"
            >
              Executar
            </button>
            <button
              type="button"
              disabled={busy !== null || !selectedId}
              onClick={() => void removeWorkflow()}
              className="cursor-pointer rounded-md border border-red-900 bg-transparent px-3 py-1.5 text-sm text-red-300 hover:border-red-500 disabled:cursor-not-allowed disabled:opacity-50"
            >
              Excluir workflow
            </button>
          </div>
        </header>

        {error && (
          <div
            role="alert"
            className="rounded-lg border border-red-800 bg-[#2a1215] px-4 py-3 text-sm text-red-200"
          >
            {error}
          </div>
        )}
        {notice && (
          <p className="rounded-lg border border-emerald-800 bg-[#10261d] px-4 py-3 text-sm text-emerald-200">
            {notice}
          </p>
        )}

        <div className="grid gap-4 lg:grid-cols-[210px_1fr]">
          <aside
            aria-label="Workflows salvos"
            className="rounded-xl border border-ryo-border bg-ryo-elevated p-3"
          >
            <h3 className="mb-2 text-sm font-semibold">Salvos</h3>
            {workflows.length === 0 ? (
              <p className="text-xs text-ryo-muted">
                Nenhum workflow salvo.
              </p>
            ) : (
              <ul className="space-y-1.5">
                {workflows.map((workflow) => (
                  <li key={workflow.id}>
                    <button
                      type="button"
                      aria-pressed={selectedId === workflow.id}
                      onClick={() => void openWorkflow(workflow)}
                      className={`w-full cursor-pointer rounded-md border px-2.5 py-1.5 text-left text-sm ${
                        selectedId === workflow.id
                          ? "border-ryo-accent bg-ryo-bg text-ryo-text"
                          : "border-transparent text-ryo-muted hover:border-ryo-border hover:text-ryo-text"
                      }`}
                    >
                      <span className="block truncate">{workflow.name}</span>
                      <span className="block text-[0.65rem] text-ryo-muted">
                        v{workflow.version}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </aside>

          <div className="space-y-4">
            <div className="grid gap-3 rounded-xl border border-ryo-border bg-ryo-elevated p-4 md:grid-cols-2">
              <label className="flex flex-col gap-1 text-xs text-ryo-muted">
                Nome do workflow
                <input
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                  placeholder="ex.: Resumir documento"
                  className="rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2 text-sm text-ryo-text outline-none focus:border-ryo-accent"
                />
              </label>
              <label className="flex flex-col gap-1 text-xs text-ryo-muted">
                Descrição
                <input
                  value={description}
                  onChange={(event) => setDescription(event.target.value)}
                  placeholder="opcional"
                  className="rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2 text-sm text-ryo-text outline-none focus:border-ryo-accent"
                />
              </label>
            </div>

            <div className="flex items-center justify-between gap-2">
              <h3 className="text-sm font-semibold">Canvas</h3>
              <button
                type="button"
                onClick={addStep}
                className="cursor-pointer rounded-md border border-ryo-border bg-ryo-elevated px-3 py-1.5 text-xs text-ryo-text hover:border-ryo-accent"
              >
                Adicionar passo
              </button>
            </div>

            <div
              data-testid="workflow-canvas"
              className="workflow-grid relative h-[460px] overflow-auto rounded-xl border border-ryo-border"
            >
              <svg
                className="pointer-events-none absolute inset-0 h-full w-full"
                aria-hidden="true"
              >
                {edges.map((edge) => (
                  <line
                    key={edge.key}
                    data-edge={edge.key}
                    x1={edge.x1}
                    y1={edge.y1}
                    x2={edge.x2}
                    y2={edge.y2}
                    stroke="#67e8f9"
                    strokeWidth={2}
                    strokeDasharray="6 4"
                  />
                ))}
              </svg>
              {steps.length === 0 && (
                <p className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 text-sm text-ryo-muted">
                  Adicione um passo para começar.
                </p>
              )}
              {steps.map((step) => {
                const position = step.position ?? { x: 0, y: 0 };
                return (
                  <div
                    key={step.id}
                    data-testid={`workflow-node-${step.id}`}
                    onPointerDown={(event) => handleNodePointerDown(event, step)}
                    style={{
                      left: `${position.x}px`,
                      top: `${position.y}px`,
                      width: `${NODE_WIDTH}px`,
                    }}
                    className={`absolute cursor-grab touch-none select-none rounded-xl border bg-ryo-elevated p-3 shadow-lg ${
                      selectedStepId === step.id
                        ? "border-ryo-accent"
                        : "border-ryo-border"
                    } ${draggingId === step.id ? "opacity-80" : ""}`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate text-sm font-semibold">
                        {step.name || step.id}
                      </span>
                      <span className="shrink-0 text-[0.62rem] uppercase tracking-wide text-ryo-muted">
                        {step.step_type}
                      </span>
                    </div>
                    <p className="mt-1 truncate font-mono text-[0.68rem] text-ryo-muted">
                      {step.id}
                    </p>
                    <p className="mt-1 truncate font-mono text-xs text-ryo-accent">
                      {step.tool_name || "(sem ferramenta)"}
                    </p>
                  </div>
                );
              })}
            </div>

            {selectedStep ? (
              <section
                aria-label="Editor do passo"
                className="rounded-xl border border-ryo-border bg-ryo-elevated p-4"
              >
                <div className="mb-3 flex items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold">Editar passo</h3>
                  <button
                    type="button"
                    onClick={() => removeStep(selectedStep.id)}
                    className="cursor-pointer rounded-md border border-red-900 px-2.5 py-1 text-xs text-red-300 hover:border-red-500"
                  >
                    Remover passo
                  </button>
                </div>
                <div className="grid gap-3 md:grid-cols-2">
                  <label className="flex flex-col gap-1 text-xs text-ryo-muted">
                    ID do passo
                    <input
                      value={selectedStep.id}
                      onChange={(event) =>
                        renameStep(selectedStep.id, event.target.value)
                      }
                      className="rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2 font-mono text-sm text-ryo-text outline-none focus:border-ryo-accent"
                    />
                  </label>
                  <label className="flex flex-col gap-1 text-xs text-ryo-muted">
                    Nome do passo
                    <input
                      value={selectedStep.name}
                      onChange={(event) =>
                        updateStep(selectedStep.id, {
                          name: event.target.value,
                        })
                      }
                      className="rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2 text-sm text-ryo-text outline-none focus:border-ryo-accent"
                    />
                  </label>
                  <label className="flex flex-col gap-1 text-xs text-ryo-muted">
                    Tipo do passo
                    <select
                      value={selectedStep.step_type}
                      onChange={(event) =>
                        updateStep(selectedStep.id, {
                          step_type: event.target
                            .value as WorkflowStepDefinition["step_type"],
                        })
                      }
                      className="rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2 text-sm text-ryo-text outline-none focus:border-ryo-accent"
                    >
                      <option value="tool">Ferramenta (tool)</option>
                      <option value="agent">Agente (agent)</option>
                      <option value="ai_complete">
                        IA (ai_complete)
                      </option>
                    </select>
                  </label>
                  <label className="flex flex-col gap-1 text-xs text-ryo-muted">
                    Ferramenta
                    <input
                      value={selectedStep.tool_name}
                      onChange={(event) =>
                        updateStep(selectedStep.id, {
                          tool_name: event.target.value,
                        })
                      }
                      placeholder="ex.: echo ou plugin.text-toolkit.word_count"
                      className="rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2 font-mono text-sm text-ryo-text outline-none focus:border-ryo-accent"
                    />
                  </label>
                  <label className="flex flex-col gap-1 text-xs text-ryo-muted md:col-span-2">
                    Argumentos (JSON)
                    <textarea
                      rows={4}
                      value={argsText}
                      onChange={(event) => handleArgsChange(event.target.value)}
                      className="rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2 font-mono text-sm text-ryo-text outline-none focus:border-ryo-accent"
                    />
                  </label>
                  {argsError && (
                    <p className="text-xs text-red-300 md:col-span-2">
                      {argsError}
                    </p>
                  )}
                  <label className="flex flex-col gap-1 text-xs text-ryo-muted">
                    Condição
                    <input
                      value={selectedStep.condition ?? ""}
                      onChange={(event) =>
                        updateStep(selectedStep.id, {
                          condition: event.target.value,
                        })
                      }
                      placeholder="opcional"
                      className="rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2 text-sm text-ryo-text outline-none focus:border-ryo-accent"
                    />
                  </label>
                  <div className="grid grid-cols-2 gap-3">
                    <label className="flex flex-col gap-1 text-xs text-ryo-muted">
                      Tentativas
                      <input
                        type="number"
                        min={0}
                        max={5}
                        value={selectedStep.max_retries ?? 0}
                        onChange={(event) =>
                          updateStep(selectedStep.id, {
                            max_retries: Number(event.target.value),
                          })
                        }
                        className="rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2 text-sm text-ryo-text outline-none focus:border-ryo-accent"
                      />
                    </label>
                    <label className="flex flex-col gap-1 text-xs text-ryo-muted">
                      Timeout (s)
                      <input
                        type="number"
                        min={1}
                        max={3600}
                        value={selectedStep.timeout ?? 60}
                        onChange={(event) =>
                          updateStep(selectedStep.id, {
                            timeout: Number(event.target.value),
                          })
                        }
                        className="rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2 text-sm text-ryo-text outline-none focus:border-ryo-accent"
                      />
                    </label>
                  </div>
                  <div className="md:col-span-2">
                    <p className="mb-1.5 text-xs text-ryo-muted">
                      Dependências
                    </p>
                    {steps.filter((other) => other.id !== selectedStep.id)
                      .length === 0 ? (
                      <p className="text-xs text-ryo-muted">
                        Adicione outro passo para conectar dependências.
                      </p>
                    ) : (
                      <div className="flex flex-wrap gap-3">
                        {steps
                          .filter((other) => other.id !== selectedStep.id)
                          .map((other) => (
                            <label
                              key={other.id}
                              className="flex items-center gap-1.5 text-xs text-ryo-text"
                            >
                              <input
                                type="checkbox"
                                checked={(
                                  selectedStep.depends_on ?? []
                                ).includes(other.id)}
                                onChange={(event) =>
                                  toggleDependency(
                                    selectedStep.id,
                                    other.id,
                                    event.target.checked,
                                  )
                                }
                              />
                              Depende de {other.id}
                            </label>
                          ))}
                      </div>
                    )}
                  </div>
                </div>
              </section>
            ) : (
              <p className="text-sm text-ryo-muted">
                Selecione ou adicione um passo para editar.
              </p>
            )}

            {validation && (
              <section
                aria-label="Validação"
                className="rounded-xl border border-ryo-border bg-ryo-elevated p-4"
              >
                <h3 className="mb-2 text-sm font-semibold">
                  Validação: {validation.valid ? "válido" : "inválido"}
                </h3>
                {(validation.errors?.length ?? 0) > 0 && (
                  <ul className="list-inside list-disc space-y-1 text-xs text-red-300">
                    {validation.errors?.map((issue, index) => (
                      <li key={`err-${issue.step_id}-${issue.field}-${index}`}>
                        {issue.step_id ? `${issue.step_id}: ` : ""}
                        {issue.message}
                      </li>
                    ))}
                  </ul>
                )}
                {(validation.warnings?.length ?? 0) > 0 && (
                  <ul className="mt-2 list-inside list-disc space-y-1 text-xs text-amber-300">
                    {validation.warnings?.map((issue, index) => (
                      <li key={`warn-${issue.step_id}-${issue.field}-${index}`}>
                        {issue.step_id ? `${issue.step_id}: ` : ""}
                        {issue.message}
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            )}

            {lastRun && (
              <section
                aria-label="Resultado da execução"
                className="rounded-xl border border-ryo-border bg-ryo-elevated p-4"
              >
                <h3 className="mb-2 text-sm font-semibold">
                  Execução {lastRun.id} · {lastRun.status}
                </h3>
                {lastRun.error && (
                  <p className="mb-2 text-xs text-red-300">{lastRun.error}</p>
                )}
                <ul className="space-y-1.5 text-xs">
                  {(lastRun.steps ?? []).map((stepRun) => (
                    <li
                      key={stepRun.id}
                      className="rounded-md border border-ryo-border bg-ryo-bg px-3 py-2"
                    >
                      <span className="font-semibold">
                        {stepRun.name || stepRun.id}
                      </span>{" "}
                      · {stepRun.status}
                      {(stepRun.result || stepRun.error) && (
                        <pre className="mt-1 whitespace-pre-wrap break-words font-mono text-[0.68rem] text-ryo-muted">
                          {stepRun.result || stepRun.error}
                        </pre>
                      )}
                    </li>
                  ))}
                </ul>
              </section>
            )}

            <section
              aria-label="Histórico de execuções"
              className="rounded-xl border border-ryo-border bg-ryo-elevated p-4"
            >
              <h3 className="mb-2 text-sm font-semibold">Histórico</h3>
              {runs.length === 0 ? (
                <p className="text-xs text-ryo-muted">
                  Nenhuma execução registrada.
                </p>
              ) : (
                <ul className="space-y-1.5 text-xs">
                  {runs.map((run) => (
                    <li
                      key={run.id}
                      data-run-id={run.id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-ryo-border bg-ryo-bg px-3 py-2"
                    >
                      <span>
                        <span className="font-mono">{run.id}</span> ·{" "}
                        {run.status}
                      </span>
                      <span className="text-ryo-muted">
                        {run.duration_ms} ms · {run.started_at}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>
        </div>
      </div>
    </main>
  );
}
