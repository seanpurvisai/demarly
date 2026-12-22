"use client";

import { Ellipsis, Globe, Inbox, LayoutGrid, List as ListIcon, Network, Pencil, Plus, Search, Terminal, Trash2 } from "lucide-react";
import Link from "next/link";
import { useCallback, useState, type ReactNode } from "react";

import { BrandLockup, BrandMark } from "@/components/shell/brand";
import { useNeedsYouCount } from "@/components/shell/needs-you";
import { ThemeSwitch } from "@/components/theme/theme-switch";
import { useTheme } from "@/components/theme/theme-provider";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Panel, PanelBody, PanelDescription, PanelFooter, PanelHeader, PanelTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { CodeBlock } from "@/components/ui/code-block";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { DecisionInbox } from "@/components/ui/decision-inbox";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { DropZone } from "@/components/ui/drop-zone";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuShortcut,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { EmptyState } from "@/components/ui/empty-state";
import { FormField } from "@/components/ui/form-field";
import { HoverCard } from "@/components/ui/hover-card";
import { IdTag } from "@/components/ui/id-tag";
import { Input } from "@/components/ui/input";
import { Kbd } from "@/components/ui/kbd";
import { List, ListRow } from "@/components/ui/list";
import { Notice } from "@/components/ui/notice";
import { NotificationStack } from "@/components/ui/notification-stack";
import { NumberTicker } from "@/components/ui/number-ticker";
import { Page, Separator } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { ChoiceCard, RadioGroup, RadioItem } from "@/components/ui/radio-group";
import { ScrollArea } from "@/components/ui/scroll-area";
import { SectionSlug } from "@/components/ui/section-slug";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Sheet, SheetBody, SheetContent, SheetDescription, SheetFooter, SheetHeader, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { ShimmerBlock, ShimmerText } from "@/components/ui/shimmer";
import { Skeleton, SkeletonRows } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { StatusPill } from "@/components/ui/status-pill";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsList, TabsPanel, TabsTab } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { ThinkingLoader } from "@/components/ui/thinking-loader";
import { useToast } from "@/components/ui/toast";
import { ToggleGroup } from "@/components/ui/toggle-group";
import { ToolCallCard, ToolCallGroup } from "@/components/ui/tool-call-card";
import { Tooltip } from "@/components/ui/tooltip";
import { Working } from "@/components/ui/working";
import { AgentEmblemShowcase } from "@/features/agents/emblem-showcase";
import { ORCHESTRATOR_NAME } from "@/lib/brand";
import { formatBytes, formatDuration, formatRelative } from "@/lib/format";
import { AGENT_STATUSES, CONNECTOR_STATUSES, HANDOFF_STATES, KNOWLEDGE_STATUSES } from "@/lib/status";
import { cn } from "@/lib/utils";

import { contrastRows } from "./contrast-data";

function Section({ id, title, children, note }: { id: string; title: string; children: ReactNode; note?: ReactNode }) {
  return (
    <section id={id} className="scroll-mt-6 py-8">
      <h2 className="font-display text-section">{title}</h2>
      {note ? <p className="mt-1 max-w-[46rem] text-small text-muted-foreground">{note}</p> : null}
      <div className="mt-5">{children}</div>
    </section>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid gap-3 py-3 md:grid-cols-[10rem_1fr] md:items-center">
      <p className="text-caption font-medium text-subtle-foreground">{label}</p>
      <div className="flex flex-wrap items-center gap-3">{children}</div>
    </div>
  );
}

/** A themed region: the same primitives in a fixed theme, whatever <html> carries. */
function ThemeFrame({ theme, children }: { theme: "dark" | "light"; children: ReactNode }) {
  return (
    <div data-theme={theme} className="min-w-0 rounded-xl border border-rule bg-background p-5 shadow-sm">
      <p className="mb-4 text-caption font-medium text-subtle-foreground">{theme === "dark" ? "Dark (default)" : "Light"}</p>
      {children}
    </div>
  );
}

function PreviewSample() {
  return (
    <div className="flex flex-col gap-4">
      <BrandLockup height={22} />
      <div className="flex flex-wrap gap-2">
        <Button variant="primary">Hand off</Button>
        <Button>Secondary</Button>
        <Button variant="ghost">Ghost</Button>
        <Button variant="danger-ghost">Remove</Button>
      </div>
      <Input placeholder="Search knowledge" aria-label="Search knowledge (preview)" />
      <div className="flex flex-wrap gap-2">
        <StatusPill status="ready" />
        <StatusPill status="working" />
        <StatusPill status="needs_you" />
        <StatusPill status="failed" />
        <StatusPill status="offline" />
      </div>
      <Panel>
        <PanelHeader>
          <PanelTitle>Claude Code</PanelTitle>
          <Badge variant="accent">kb:read</Badge>
        </PanelHeader>
        <PanelBody className="flex flex-col gap-3 text-small">
          <p className="text-muted-foreground">
            Working on <IdTag id="ho_0042" /> for {formatDuration(252_000)}.
          </p>
          <label className="flex items-center gap-3">
            <Switch defaultChecked /> Writes need my approval
          </label>
          <label className="flex items-center gap-2">
            <Checkbox defaultChecked /> Read mail
          </label>
        </PanelBody>
      </Panel>
      <Notice tone="attention" title="Gmail needs sign-in" />
    </div>
  );
}

type Swatch = { token: string; use: string };
const SURFACES: Swatch[] = [
  { token: "--sunken", use: "App frame, rail, wells" },
  { token: "--background", use: "Main canvas" },
  { token: "--surface", use: "Cards, panels, inputs" },
  { token: "--raised", use: "A step above surface" },
  { token: "--overlay", use: "Menus, popovers, dialogs, toasts" },
  { token: "--surface-muted", use: "Code, tracks, table head" },
  { token: "--hover", use: "Hover wash (translucent)" },
  { token: "--selected", use: "Selected wash (translucent)" },
];
const LINES: Swatch[] = [
  { token: "--rule", use: "Quiet edges and separators" },
  { token: "--rule-strong", use: "Overlays, secondary buttons" },
  { token: "--control", use: "Input outlines (3:1)" },
  { token: "--ring", use: "Focus ring (3:1)" },
];
const INKS: Swatch[] = [
  { token: "--foreground", use: "Text" },
  { token: "--muted-foreground", use: "Secondary text" },
  { token: "--subtle-foreground", use: "Hints, placeholders, meta" },
  { token: "--accent", use: "Lime: links, ids, live, selection" },
  { token: "--primary", use: "One solid action per view" },
  { token: "--success", use: "Ready, done, connected" },
  { token: "--attention", use: "Needs you, sign-in" },
  { token: "--danger", use: "Failed, destructive" },
  { token: "--info", use: "Informational" },
];

function SwatchGrid({ items }: { items: Swatch[] }) {
  return (
    <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
      {items.map((c) => (
        <div key={c.token} className="flex items-center gap-3 rounded-lg border border-rule bg-surface p-2">
          <span className="grid size-10 shrink-0 grid-cols-2 overflow-hidden rounded-md border border-rule-strong">
            <span data-theme="dark" style={{ background: `var(${c.token})` }} />
            <span data-theme="light" style={{ background: `var(${c.token})` }} />
          </span>
          <div className="min-w-0">
            <p className="truncate font-mono text-caption text-foreground">{c.token}</p>
            <p className="truncate text-caption text-muted-foreground">{c.use}</p>
          </div>
        </div>
      ))}
    </div>
  );
}

function ContrastTable({ theme }: { theme: "dark" | "light" }) {
  const [rows, setRows] = useState<ReturnType<typeof contrastRows>>([]);
  const measure = useCallback((node: HTMLSpanElement | null) => {
    if (!node) return;
    const style = getComputedStyle(node);
    setRows(contrastRows((name) => style.getPropertyValue("--" + name)));
  }, []);
  return (
    <div className="max-h-96 overflow-auto rounded-lg border border-rule">
      <span hidden data-theme={theme} ref={measure} />
      <Table>
        <TableHeader className="sticky top-0 bg-surface">
          <TableRow>
            <TableHead>Foreground</TableHead>
            <TableHead>On</TableHead>
            <TableHead className="text-right">Ratio</TableHead>
            <TableHead className="text-right">Needs</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((r, i) => (
            <TableRow key={`${r.fg}-${r.bg}-${i}`}>
              <TableCell className="font-mono text-caption">{r.fg}</TableCell>
              <TableCell className="font-mono text-caption text-muted-foreground">{r.bg}</TableCell>
              <TableCell className="text-right">{r.ratio.toFixed(2)}</TableCell>
              <TableCell className="text-right text-muted-foreground">
                {r.need === 1 ? "decor" : r.need}
                {r.need > 1 ? (r.ratio >= r.need ? " · pass" : " · FAIL") : null}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

function TokenCanvasDemo() {
  // Shows the canvas pattern from DEV-web.md: read tokens, redraw on theme change.
  const { theme } = useTheme();
  return (
    <p className="text-caption text-subtle-foreground">
      Canvas and SVG code reads these with <code>useThemeColors()</code> from <code>@/components/theme/theme-colors</code> and
      redraws on change. Current theme: <span className="font-medium text-foreground">{theme}</span>.
    </p>
  );
}

export function KitchenSink() {
  const { toast } = useToast();
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [dangerOpen, setDangerOpen] = useState(false);
  const [files, setFiles] = useState<File[]>([]);
  const [text, setText] = useState("Grows as you type.\nTry adding a few lines.");
  const [needsYou, setNeedsYou] = useState<number | null>(null);
  const [selectedRow, setSelectedRow] = useState("agt_7");
  const [pending, setPending] = useState(false);
  const [view, setView] = useState<"board" | "list">("board");
  const [ticker, setTicker] = useState(1204);
  const [thinkingDone, setThinkingDone] = useState(false);
  useNeedsYouCount(needsYou, "/dev/ui#shell");

  const now = new Date();

  return (
    <Page>
      <PageHeader
        slug="Foundation"
        title="UI kit"
        description="Every primitive in src/components/ui, in each state, in both themes. Copy usage from src/app/(app)/dev/ui/kitchen-sink.tsx."
        actions={
          <>
            <Button variant="secondary">Secondary</Button>
            <Button variant="primary">The one primary</Button>
          </>
        }
      />

      <div className="mb-2 flex flex-wrap items-center justify-between gap-4">
        <nav aria-label="Sections" className="flex flex-wrap gap-x-4 gap-y-1 text-small">
          {[
            ["themes", "Themes"],
            ["tokens", "Tokens"],
            ["type", "Type"],
            ["buttons", "Buttons"],
            ["forms", "Forms"],
            ["choices", "Choices"],
            ["status", "Status"],
            ["ids", "Ids and code"],
            ["data", "Data"],
            ["overlays", "Overlays"],
            ["feedback", "Feedback"],
            ["agent", "Agent UI"],
            ["emblem", "Agent emblem"],
            ["empty", "Empty state"],
            ["shell", "Shell"],
          ].map(([id, label]) => (
            <a key={id} href={`#${id}`} className="text-accent underline decoration-accent/40 underline-offset-4 hover:decoration-accent">
              {label}
            </a>
          ))}
        </nav>
        <div className="w-64">
          <ThemeSwitch showLabels />
        </div>
      </div>

      <Section
        id="themes"
        title="Both themes"
        note="The same primitives rendered under data-theme='dark' and data-theme='light'. Popups (menus, dialogs, toasts) portal to <body> and follow the page theme: use the switch above."
      >
        <div className="grid gap-4 lg:grid-cols-2">
          <ThemeFrame theme="dark">
            <PreviewSample />
          </ThemeFrame>
          <ThemeFrame theme="light">
            <PreviewSample />
          </ThemeFrame>
        </div>
      </Section>

      <Section
        id="tokens"
        title="Tokens"
        note="Each swatch shows dark on the left and light on the right. Use the Tailwind names (bg-surface, text-muted-foreground, border-rule ...) or var(--token) in canvas and SVG code. Never hex."
      >
        <div className="flex flex-col gap-6">
          <div>
            <SectionSlug className="mb-2">Surfaces</SectionSlug>
            <SwatchGrid items={SURFACES} />
          </div>
          <div>
            <SectionSlug className="mb-2">Edges</SectionSlug>
            <SwatchGrid items={LINES} />
          </div>
          <div>
            <SectionSlug className="mb-2">Text and status</SectionSlug>
            <SwatchGrid items={INKS} />
          </div>
          <div>
            <SectionSlug className="mb-2">Radii and elevation</SectionSlug>
            <div className="flex flex-wrap items-end gap-4">
              {[
                ["rounded-xs", "4 chips"],
                ["rounded-sm", "6 controls"],
                ["rounded-md", "8 nav"],
                ["rounded-lg", "10 cards"],
                ["rounded-xl", "12 canvas"],
                ["rounded-2xl", "16 dialogs"],
              ].map(([r, l]) => (
                <div key={r} className="flex flex-col items-center gap-1.5">
                  <span className={cn("size-14 border border-rule-strong bg-surface", r)} />
                  <span className="text-caption text-muted-foreground">{l}</span>
                </div>
              ))}
              {["shadow-xs", "shadow-sm", "shadow-md", "shadow-lg", "shadow-xl"].map((s) => (
                <div key={s} className="flex flex-col items-center gap-1.5">
                  <span className={cn("size-14 rounded-lg border border-rule bg-surface", s)} />
                  <span className="text-caption text-muted-foreground">{s}</span>
                </div>
              ))}
            </div>
          </div>
          <TokenCanvasDemo />
          <details className="rounded-lg border border-rule bg-surface p-4">
            <summary className="cursor-pointer text-small font-medium">
              Contrast in both themes
            </summary>
            <div className="mt-4 grid gap-4 xl:grid-cols-2">
              <div>
                <p className="mb-2 text-caption font-medium text-subtle-foreground">Dark</p>
                <ContrastTable theme="dark" />
              </div>
              <div>
                <p className="mb-2 text-caption font-medium text-subtle-foreground">Light</p>
                <ContrastTable theme="light" />
              </div>
            </div>
          </details>
        </div>
      </Section>

      <Section id="type" title="Type" note="Instrument Sans for everything. Young Serif (font-brand) only for the wordmark and page titles. 12px is the floor.">
        <div className="flex flex-col gap-4">
          <p className="font-brand text-display">Give your agents a source.</p>
          <p className="font-brand text-[1.75rem] leading-9">Page title · 28px Young Serif (PageHeader)</p>
          <p className="font-display text-title">Page title, sans · 24px semibold (titleFace=&quot;sans&quot;)</p>
          <p className="font-display text-section">Section, panel and dialog title · 16px semibold</p>
          <p className="text-body">Body · 15px. Name the work: what comes in, what happens to it, and what the next person can do.</p>
          <p className="text-small">Small · 13px. Controls, rows, most UI text.</p>
          <p className="text-small font-medium">Small medium · labels and emphasis</p>
          <p className="text-caption text-muted-foreground">Caption · 12px. Table heads, hints, timestamps.</p>
          <SectionSlug>Section slug · 13px medium lime, sentence case</SectionSlug>
          <p className="text-small">
            Tabular figures: <span className="tabular">10:42 · 1,204 · 07:05</span> · mono: <code>demarly_whoami</code> · emphasis uses <em>semibold, not italic</em>
          </p>
          <p className="text-small">
            Link: <a href="#type" className="text-accent underline underline-offset-4">Follow the citation</a>
          </p>
        </div>
      </Section>

      <Section id="buttons" title="Buttons" note="One solid lime primary per view. Secondary for the rest. Danger only inside a confirm step. Buttons press to 97% while held.">
        <Row label="Variants">
          <Button variant="primary">Primary</Button>
          <Button variant="secondary">Secondary</Button>
          <Button variant="ghost">Ghost</Button>
          <Button variant="danger">Danger</Button>
          <Button variant="danger-ghost">
            <Trash2 aria-hidden="true" /> Remove
          </Button>
          <Button variant="link">Link</Button>
        </Row>
        <Row label="Disabled">
          <Button variant="primary" disabled>
            Primary
          </Button>
          <Button variant="secondary" disabled>
            Secondary
          </Button>
          <Button variant="ghost" disabled>
            Ghost
          </Button>
          <Button variant="danger" disabled>
            Danger
          </Button>
        </Row>
        <Row label="Pending">
          <Button
            variant="primary"
            pending={pending}
            onClick={() => {
              setPending(true);
              setTimeout(() => setPending(false), 2000);
            }}
          >
            {pending ? "Sending" : "Send handoff"}
          </Button>
          <Button variant="secondary" pending>
            Saving
          </Button>
        </Row>
        <Row label="Sizes">
          <Button size="sm">Small 28</Button>
          <Button size="md">Medium 32</Button>
          <Button size="lg">Large 40</Button>
          <Tooltip content="Edit">
            <Button size="icon" variant="ghost" aria-label="Edit">
              <Pencil aria-hidden="true" />
            </Button>
          </Tooltip>
          <Tooltip content="Add">
            <Button size="icon-sm" variant="secondary" aria-label="Add">
              <Plus aria-hidden="true" />
            </Button>
          </Tooltip>
        </Row>
        <Row label="As a link">
          <Button variant="secondary" render={<Link href="/agents" />} nativeButton={false}>
            Open agents
          </Button>
        </Row>
      </Section>

      <Section id="forms" title="Forms">
        <div className="grid max-w-[40rem] gap-5">
          <FormField label="Agent name" hint="Shown on the map and in handoffs.">
            <Input placeholder="Claude Code on vps-2" />
          </FormField>
          <FormField label="Endpoint" error="Use an https address, or localhost while testing.">
            <Input defaultValue="http://example.com/runs" />
          </FormField>
          <FormField label="Label" optional>
            <Input disabled defaultValue="Disabled input" />
          </FormField>
          <FormField label="Brief" hint="Auto-grows up to 12 lines.">
            <Textarea value={text} onChange={(e) => setText(e.target.value)} />
          </FormField>
          <FormField label="Refresh">
            {(field) => (
              <Select items={{ daily: "Daily at 06:00", weekly: "Mondays", manual: "On demand" }} defaultValue="daily">
                <SelectTrigger {...field}>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="daily">Daily at 06:00</SelectItem>
                  <SelectItem value="weekly">Mondays</SelectItem>
                  <SelectItem value="manual">On demand</SelectItem>
                </SelectContent>
              </Select>
            )}
          </FormField>
          <div className="flex flex-col gap-1">
            <label className="flex min-h-8 items-center gap-2 text-small pointer-coarse:min-h-11">
              <Checkbox defaultChecked /> Read mail
            </label>
            <label className="flex min-h-8 items-center gap-2 text-small pointer-coarse:min-h-11">
              <Checkbox /> Send mail
            </label>
            <label className="flex min-h-8 items-center gap-2 text-small pointer-coarse:min-h-11">
              <Checkbox indeterminate /> Some calendars
            </label>
            <label className="flex min-h-8 items-center gap-2 text-small text-muted-foreground pointer-coarse:min-h-11">
              <Checkbox disabled /> Delete mail (not offered)
            </label>
          </div>
          <div className="flex flex-col gap-2">
            <label className="flex items-center gap-3 text-small">
              <Switch defaultChecked /> Writes need my approval
            </label>
            <label className="flex items-center gap-3 text-small">
              <Switch /> Allow this agent to delegate
            </label>
            <label className="flex items-center gap-3 text-small text-muted-foreground">
              <Switch disabled /> Disabled
            </label>
          </div>
          <DropZone
            accept=".md,.txt,.pdf,.docx"
            hint="Markdown, text, PDF or Word. Up to 20 MB each."
            onFiles={(f) => {
              setFiles(f);
              toast({ title: `${f.length} file${f.length === 1 ? "" : "s"} ready to upload`, tone: "success" });
            }}
          />
          {files.length ? (
            <ul className="text-small">
              {files.map((f) => (
                <li key={f.name} className="flex justify-between border-b border-rule py-1">
                  <span>{f.name}</span>
                  <span className="tabular text-muted-foreground">{formatBytes(f.size)}</span>
                </li>
              ))}
            </ul>
          ) : null}
          <DropZone disabled title="Uploads are paused" onFiles={() => undefined} />
        </div>
      </Section>

      <Section id="choices" title="Choices" note="New: segmented control and toggle group (affectUI), radio group and choice cards (Base UI).">
        <Row label="Segmented">
          <SegmentedControl
            aria-label="View"
            value={view}
            onChange={(v) => setView(v as "board" | "list")}
            options={[
              { value: "board", label: "Board", icon: <LayoutGrid aria-hidden="true" /> },
              { value: "list", label: "List", icon: <ListIcon aria-hidden="true" /> },
            ]}
          />
          <SegmentedControl
            aria-label="Filter"
            variant="tray"
            size="sm"
            defaultValue="all"
            options={[
              { value: "all", label: "All", count: 12 },
              { value: "needs", label: "Needs you", count: 2 },
              { value: "done", label: "Done" },
            ]}
          />
        </Row>
        <Row label="Segmented underline">
          <SegmentedControl
            aria-label="Section"
            variant="underline"
            defaultValue="page"
            options={[
              { value: "page", label: "Page" },
              { value: "records", label: "Records" },
              { value: "retrieval", label: "Retrieval" },
            ]}
          />
        </Row>
        <Row label="Toggle group">
          <ToggleGroup
            aria-label="Scopes"
            defaultValue={["read"]}
            items={[
              { value: "read", label: "Read" },
              { value: "write", label: "Write" },
              { value: "delete", label: "Delete", disabled: true },
            ]}
          />
          <ToggleGroup
            type="single"
            variant="tray"
            aria-label="Layout"
            defaultValue="grid"
            items={[
              { value: "grid", icon: <LayoutGrid aria-hidden="true" />, ariaLabel: "Grid" },
              { value: "list", icon: <ListIcon aria-hidden="true" />, ariaLabel: "List" },
            ]}
          />
        </Row>
        <Row label="Radio group">
          <RadioGroup aria-label="Approval" defaultValue="ask">
            <RadioItem value="ask" label="Ask me first" description="Writes wait for your yes." />
            <RadioItem value="auto" label="Run without asking" />
            <RadioItem value="never" label="Never write" disabled />
          </RadioGroup>
        </Row>
        <div className="py-3">
          <p className="mb-3 text-caption font-medium text-subtle-foreground">Choice cards</p>
          <RadioGroup aria-label="How it connects" variant="cards" defaultValue="mailbox" className="max-w-[40rem] sm:grid-cols-2">
            <ChoiceCard value="mailbox" icon={<Inbox />} label="Mailbox" description="The agent polls Demarly for work." />
            <ChoiceCard value="http" icon={<Globe />} label="Runs HTTP" description="Demarly calls the agent." meta={<Badge>Beta</Badge>} />
            <ChoiceCard value="mcp" icon={<Terminal />} label="MCP only" description="Tools and knowledge, no handoffs." />
            <ChoiceCard value="off" icon={<Network />} label="Not yet" description="Add it to the map later." disabled />
          </RadioGroup>
        </div>
      </Section>

      <Section id="status" title="Status vocabulary" note="Always word + glyph. Success is green + check, live work is lime with moving dots, attention is ochre + triangle, failure is red + cross.">
        {[
          ["Agent", AGENT_STATUSES],
          ["Handoff", HANDOFF_STATES],
          ["Connector", CONNECTOR_STATUSES],
          ["Knowledge", KNOWLEDGE_STATUSES],
        ].map(([name, list]) => (
          <Row key={name as string} label={name as string}>
            {(list as readonly string[]).map((s) => (
              <StatusPill key={s} status={s} />
            ))}
          </Row>
        ))}
        <Row label="Plain (dense rows)">
          <StatusPill status="ready" variant="plain" />
          <StatusPill status="working" variant="plain" />
          <StatusPill status="needs_you" variant="plain" />
          <StatusPill status="failed" variant="plain" />
          <StatusPill status="some_new_state" variant="plain" />
        </Row>
        <Row label="In progress">
          <Working />
          <Working label="Uploading" />
          <Working label={`${ORCHESTRATOR_NAME} is choosing an agent`} />
          <span className="inline-flex items-center gap-2 text-small text-muted-foreground">
            <Spinner label="Loading" /> Spinner (tight spots)
          </span>
          <ShimmerText>Reading sources</ShimmerText>
        </Row>
      </Section>

      <Section id="ids" title="Ids, code and keys">
        <Row label="IdTag">
          <IdTag id="ho_0042" />
          <IdTag id="SRC-01-P01" />
          <IdTag id="agt_7f3k" tone="muted" />
          <IdTag id="lnk_9qz2" copyable />
        </Row>
        <Row label="Kbd">
          <span className="text-small">
            <Kbd>Ctrl</Kbd> <Kbd>Enter</Kbd> to send
          </span>
        </Row>
        <CodeBlock label="MCP endpoint" code="http://localhost:8100/mcp/l/lnk_9qz2" />
        <CodeBlock
          className="mt-3"
          label="Tool result"
          code={JSON.stringify({ citation_id: "SRC-01-P02", page_title: "Service notes", score: 0.82 }, null, 2)}
        />
        <Row label="Format helpers">
          <span className="tabular text-small">
            {formatRelative(new Date(now.getTime() - 4 * 60_000), now)} · {formatDuration(185_000)} · {formatBytes(3_400_000)}
          </span>
        </Row>
        <Row label="Number ticker">
          <span className="font-display text-title tabular">
            <NumberTicker value={ticker} />
          </span>
          <Button size="sm" onClick={() => setTicker((n) => n + Math.round(Math.random() * 400))}>
            Add some
          </Button>
        </Row>
      </Section>

      <Section id="data" title="Tables, lists and panels" note="Rows are 40px with quiet rules. Click a row to select it (lime wash and bar).">
        <Panel className="overflow-hidden">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Agent</TableHead>
                <TableHead>Kind</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="text-right">Last handoff</TableHead>
                <TableHead className="w-12">
                  <span className="sr-only">Actions</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {[
                { id: "agt_7", name: "Claude Code", kind: "Mailbox", status: "working", ago: 3 },
                { id: "agt_8", name: "Hermes (home lab)", kind: "Runs HTTP", status: "offline", ago: 240 },
                { id: "agt_9", name: "Muse", kind: "Mailbox", status: "needs_you", ago: 12 },
              ].map((a) => (
                <TableRow key={a.id} interactive selected={selectedRow === a.id} onClick={() => setSelectedRow(a.id)}>
                  <TableCell>{a.name}</TableCell>
                  <TableCell className="text-muted-foreground">{a.kind}</TableCell>
                  <TableCell>
                    <StatusPill status={a.status} variant="plain" />
                  </TableCell>
                  <TableCell className="text-right text-muted-foreground">{formatRelative(new Date(now.getTime() - a.ago * 60_000), now)}</TableCell>
                  <TableCell>
                    <DropdownMenu>
                      <DropdownMenuTrigger render={<Button variant="ghost" size="icon-sm" aria-label={`Actions for ${a.name}`} />}>
                        <Ellipsis aria-hidden="true" />
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="end">
                        <DropdownMenuLabel>{a.name}</DropdownMenuLabel>
                        <DropdownMenuItem>
                          <Pencil aria-hidden="true" /> Rename <DropdownMenuShortcut>R</DropdownMenuShortcut>
                        </DropdownMenuItem>
                        <DropdownMenuItem>Pause</DropdownMenuItem>
                        <DropdownMenuSeparator />
                        <DropdownMenuItem variant="danger" onClick={() => setDangerOpen(true)}>
                          <Trash2 aria-hidden="true" /> Disconnect…
                        </DropdownMenuItem>
                      </DropdownMenuContent>
                    </DropdownMenu>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Panel>

        <div className="mt-8 grid gap-6 md:grid-cols-2">
          <Panel>
            <PanelHeader>
              <PanelTitle>Sources</PanelTitle>
              <Badge>3</Badge>
            </PanelHeader>
            <List aria-label="Sources">
              <ListRow selected render={<button type="button" />}>
                <span className="flex-1 truncate">Lab handbook</span>
                <StatusPill status="ready" variant="plain" />
              </ListRow>
              <ListRow render={<button type="button" />}>
                <span className="flex-1 truncate">Service notes</span>
                <StatusPill status="processing" variant="plain" />
              </ListRow>
              <ListRow render={<button type="button" />}>
                <span className="flex-1 truncate">Operating policy</span>
                <StatusPill status="failed" variant="plain" />
              </ListRow>
            </List>
          </Panel>
          <Panel>
            <PanelHeader>
              <div>
                <PanelTitle>Loading</PanelTitle>
                <PanelDescription>Skeletons stand in for content of the same shape.</PanelDescription>
              </div>
            </PanelHeader>
            <PanelBody className="flex flex-col gap-3">
              <Skeleton className="h-4 w-2/3" />
              <Skeleton className="h-4 w-1/2" />
              <SkeletonRows rows={2} />
              <div className="flex items-center gap-3">
                <ShimmerBlock width={32} height={32} radius={8} />
                <div className="flex flex-1 flex-col gap-2">
                  <ShimmerBlock width="60%" height={10} />
                  <ShimmerBlock width="40%" height={10} />
                </div>
              </div>
            </PanelBody>
            <PanelFooter className="flex-wrap justify-start">
              <Badge variant="accent">kb:read</Badge>
              <Badge variant="success">Connected</Badge>
              <Badge variant="attention">Needs sign-in</Badge>
              <Badge variant="danger">2 failed</Badge>
              <Badge variant="info">Beta</Badge>
              <Badge variant="strong">Mailbox</Badge>
              <Badge variant="count">4</Badge>
            </PanelFooter>
          </Panel>
          <Panel interactive>
            <PanelBody className="flex flex-col gap-1">
              <p className="text-small font-medium">Interactive panel</p>
              <p className="text-small text-muted-foreground">Hover for the lift. Use for cards that are links.</p>
            </PanelBody>
          </Panel>
          <Panel selected>
            <PanelBody className="flex flex-col gap-1">
              <p className="text-small font-medium">Selected panel</p>
              <p className="text-small text-muted-foreground">Lime wash and a lime edge.</p>
            </PanelBody>
          </Panel>
        </div>

        <div className="mt-8">
          <Tabs defaultValue="page">
            <TabsList>
              <TabsTab value="page">Page</TabsTab>
              <TabsTab value="records">Records</TabsTab>
              <TabsTab value="retrieval">Retrieval</TabsTab>
              <TabsTab value="access" disabled>
                Access
              </TabsTab>
            </TabsList>
            <TabsPanel value="page">
              <p className="max-w-[40rem] border-l-2 border-primary pl-4 text-body">
                Keep the incubator door closed while a run is in progress. Log every opening in the field book.
              </p>
            </TabsPanel>
            <TabsPanel value="records">
              <p className="text-small">
                <IdTag id="SRC-01-P01" /> · Lab handbook, ¶1
              </p>
            </TabsPanel>
            <TabsPanel value="retrieval">
              <p className="text-small text-muted-foreground">What an agent would get for a query.</p>
            </TabsPanel>
          </Tabs>
        </div>

        <div className="mt-8 max-w-[28rem]">
          <p className="mb-2 text-caption font-medium text-subtle-foreground">Scroll area</p>
          <ScrollArea maxHeight={160} className="rounded-lg border border-rule bg-surface">
            <ul className="p-3 text-small">
              {Array.from({ length: 14 }, (_, i) => (
                <li key={i} className="py-1">
                  <IdTag id={`SRC-01-P${String(i + 1).padStart(2, "0")}`} /> · paragraph {i + 1}
                </li>
              ))}
            </ul>
          </ScrollArea>
        </div>
      </Section>

      <Section id="overlays" title="Dialogs, sheets, menus, popovers, tooltips">
        <Row label="Overlays">
          <Dialog>
            <DialogTrigger render={<Button />}>Open dialog</DialogTrigger>
            <DialogContent>
              <DialogHeader>
                <DialogTitle>Add a text source</DialogTitle>
                <DialogDescription>Paste up to 12,000 characters. It becomes a page with citation ids.</DialogDescription>
              </DialogHeader>
              <FormField label="Name">
                <Input placeholder="Lab handbook" />
              </FormField>
              <FormField label="Text">
                <Textarea rows={4} />
              </FormField>
              <DialogFooter>
                <DialogClose render={<Button variant="secondary" />}>Cancel</DialogClose>
                <Button variant="primary">Capture source</Button>
              </DialogFooter>
            </DialogContent>
          </Dialog>

          <Sheet>
            <SheetTrigger render={<Button />}>Open side panel</SheetTrigger>
            <SheetContent>
              <SheetHeader>
                <SheetTitle>Claude Code</SheetTitle>
                <SheetDescription>Mailbox · your VPS</SheetDescription>
              </SheetHeader>
              <SheetBody className="flex flex-col gap-4">
                <StatusPill status="working" />
                <p className="text-small">
                  Working on <IdTag id="ho_0042" /> for {formatDuration(252_000)}.
                </p>
              </SheetBody>
              <SheetFooter>
                <Button variant="secondary">Pause</Button>
              </SheetFooter>
            </SheetContent>
          </Sheet>

          <Popover>
            <PopoverTrigger render={<Button />}>Popover</PopoverTrigger>
            <PopoverContent title="Gmail" description="Shared with 3 agents. Writes need your approval.">
              <div className="flex justify-end">
                <Button size="sm">Manage</Button>
              </div>
            </PopoverContent>
          </Popover>

          <HoverCard
            content={
              <div className="flex flex-col gap-1">
                <p className="text-small font-medium">Lab handbook</p>
                <p className="text-small text-muted-foreground">12 pages · updated {formatRelative(new Date(now.getTime() - 3_600_000), now)}</p>
              </div>
            }
          >
            <a href="#overlays" className="text-small text-accent underline underline-offset-4">
              Hover card on a link
            </a>
          </HoverCard>

          <Button onClick={() => setConfirmOpen(true)}>Confirm (neutral)</Button>
          <Button variant="danger-ghost" onClick={() => setDangerOpen(true)}>
            Revoke token…
          </Button>

          <Tooltip content="Tooltips label icon buttons; never the only copy of something important.">
            <Button variant="ghost">Hover or focus me</Button>
          </Tooltip>
        </Row>
        <ConfirmDialog
          open={confirmOpen}
          onOpenChange={setConfirmOpen}
          title="Send this handoff again?"
          description="Claude Code gets the same brief and context. The first attempt stays in the record."
          confirmLabel="Send again"
          onConfirm={() => new Promise((r) => setTimeout(r, 900))}
        />
        <ConfirmDialog
          open={dangerOpen}
          onOpenChange={setDangerOpen}
          title="Revoke this token?"
          description="Agents using it lose access at once. This cannot be undone."
          confirmLabel="Revoke token"
          destructive
          onConfirm={async () => {
            await new Promise((r) => setTimeout(r, 700));
            throw new Error("The API did not answer. Nothing was revoked.");
          }}
        />
      </Section>

      <Section id="feedback" title="Notices and toasts">
        <div className="flex flex-col gap-3">
          <Notice title="Demarly sent this to Claude Code on vps-2.">I will report when it returns.</Notice>
          <Notice tone="success" title="Connected as sam@example.com" />
          <Notice tone="attention" title="Hermes (home lab) did not answer. Nothing was sent." action={<Button size="sm">Try again</Button>} />
          <Notice tone="danger" title="The upload failed">
            The file is larger than 20 MB.
          </Notice>
        </div>
        <Row label="Toasts">
          <Button onClick={() => toast({ title: "Token copied", tone: "success" })}>Success</Button>
          <Button onClick={() => toast({ title: "Handoff queued", description: "HO-0042 waits for Claude Code." })}>Neutral</Button>
          <Button onClick={() => toast({ title: "Gmail needs sign-in", tone: "attention" })}>Attention</Button>
          <Button
            onClick={() =>
              toast({ title: "Could not save", description: "The API answered 500.", tone: "danger", action: { label: "Retry", onClick: () => undefined } })
            }
          >
            Danger
          </Button>
        </Row>
        <div className="max-w-[26rem] py-3">
          <p className="mb-3 text-caption font-medium text-subtle-foreground">Notification stack</p>
          <NotificationStack
            notices={[
              { id: "n1", badge: "New", title: "Composio connectors", text: "Every agent you allow now shares the same Gmail and Slack.", pattern: "orbit" },
              { id: "n2", badge: "Tip", title: "Hand off from the map", text: "Select an agent and press Hand off.", pattern: "grid" },
            ]}
          />
        </div>
      </Section>

      <Section id="agent" title="Agent UI" note="Lifted from affectUI (MIT): thinking loader, tool-call card and decision inbox, in Demarly tokens.">
        <Row label="Thinking loader">
          <ThinkingLoader phases={["Choosing an agent", "Reading the brief", "Handing off"]} loop={!thinkingDone} done={thinkingDone} />
          <ThinkingLoader variant="plain" size="sm" phases={["Searching knowledge"]} />
          <Button size="sm" variant="ghost" onClick={() => setThinkingDone((d) => !d)}>
            {thinkingDone ? "Run again" : "Finish"}
          </Button>
        </Row>
        <div className="grid gap-4 py-3 lg:grid-cols-2">
          <ToolCallGroup label="Used 2 tools" defaultOpen>
            <ToolCallCard
              name="kb_search"
              icon={<Search />}
              status="success"
              summary="Searched the register for 'incubator door'"
              duration={1500}
              args={{ query: "incubator door", limit: 5 }}
              result={{ hits: 3, top: "SRC-01-P02" }}
            />
            <ToolCallCard name="gmail_send" status="error" summary="Send the weekly digest" error="Needs sign-in" duration={400} />
          </ToolCallGroup>
          <DecisionInbox
            decisions={[
              { id: "d1", title: "Send the digest to 42 people?", detail: "Gmail · drafted by Claude Code", primary: "Send", secondary: "Hold" },
              { id: "d2", title: "Let Hermes write to the lab sheet?", detail: "Google Sheets · one-time", primary: "Allow", secondary: "Deny" },
            ]}
            onDecide={(d, a) => toast({ title: `${a === "primary" ? d.primary : d.secondary}: ${d.title}` })}
          />
        </div>
      </Section>

      <Section
        id="emblem"
        title="Agent emblem"
        note="The thread node marks an agent Demarly runs on its own computer. The woven D stays the company mark. Drawn only by ManagedMark; rules in docs/build/REDESIGN.md."
      >
        <AgentEmblemShowcase />
      </Section>

      <Section id="empty" title="Empty state">
        <Panel>
          <EmptyState
            size="inline"
            icon={<Network />}
            title="No connectors yet"
            description="Connect the apps your agents work in once. Every agent you allow uses the same accounts."
            action={<Button variant="secondary">Add a connector</Button>}
          />
        </Panel>
      </Section>

      <Section id="shell" title="Brand and shell hooks">
        <Row label="Marks">
          <BrandMark size={16} title="Woven D, 16px small cut" />
          <BrandMark size={24} title="Woven D, 24px small cut" />
          <BrandMark size={40} title="Woven D, 40px full cut" />
          <BrandLockup />
        </Row>
        <Row label="Theme switch">
          <div className="w-40">
            <ThemeSwitch />
          </div>
          <ThemeSwitch compact side="bottom" />
        </Row>
        <Row label="Needs you slot">
          <Button onClick={() => setNeedsYou((n) => (n ?? 0) + 1)}>Add one</Button>
          <Button variant="ghost" onClick={() => setNeedsYou(null)}>
            Hide
          </Button>
          <span className="text-small text-muted-foreground">Watch the top bar. Features call useNeedsYouCount(n, href).</span>
        </Row>
        <Separator className="my-4" />
        <p className="text-caption text-subtle-foreground">End of kit.</p>
      </Section>
    </Page>
  );
}
