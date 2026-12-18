import {
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type SyntheticEvent,
  type WheelEvent as ReactWheelEvent,
  useEffect,
  useId,
  useRef,
  useState,
} from "react";
import {
  AlertCircle,
  Columns2,
  Eye,
  FolderOpen,
  Image as ImageIcon,
  LoaderCircle,
  RotateCcw,
  ZoomIn,
  ZoomOut,
  X,
} from "lucide-react";
import {
  DEFAULT_INSPECTOR_ZOOM,
  DEFAULT_PREVIEW_COLOR,
  DEFAULT_SPLIT_POSITION,
  MAX_INSPECTOR_ZOOM,
  MIN_INSPECTOR_ZOOM,
  clampInspectorZoom,
  clampSplitPosition,
  fitPreviewLayout,
  normalizePreviewColor,
  resolveInspectorMode,
  stepInspectorZoom,
  type InspectorMode,
  type InspectorSurface,
  type ResultInspectorItem,
} from "./inspector";

export interface ResultInspectorProps {
  item: ResultInspectorItem;
  originalPreview?: string | null;
  resultPreview?: string | null;
  loading?: boolean;
  error?: string | null;
  reprocessDisabled?: boolean;
  onClose: () => void;
  onReveal: () => void;
  onReprocess: () => void;
}

interface PanStart {
  pointerId: number;
  x: number;
  y: number;
  scrollLeft: number;
  scrollTop: number;
}

interface PreviewSize {
  width: number;
  height: number;
}

const MODE_OPTIONS: ReadonlyArray<{
  value: InspectorMode;
  label: string;
}> = [
  { value: "original", label: "Original" },
  { value: "result", label: "Result" },
  { value: "split", label: "Split" },
];

const SURFACE_OPTIONS: ReadonlyArray<{
  value: InspectorSurface;
  label: string;
}> = [
  { value: "checker", label: "Checker" },
  { value: "white", label: "White" },
  { value: "black", label: "Black" },
  { value: "custom", label: "Custom" },
];

export function ResultInspector({
  item,
  originalPreview,
  resultPreview,
  loading = false,
  error,
  reprocessDisabled = false,
  onClose,
  onReveal,
  onReprocess,
}: ResultInspectorProps) {
  const [requestedMode, setRequestedMode] = useState<InspectorMode>("split");
  const [surface, setSurface] = useState<InspectorSurface>("checker");
  const [customColor, setCustomColor] = useState(DEFAULT_PREVIEW_COLOR);
  const [zoom, setZoom] = useState(DEFAULT_INSPECTOR_ZOOM);
  const [splitPosition, setSplitPosition] = useState(DEFAULT_SPLIT_POSITION);
  const [peekOriginal, setPeekOriginal] = useState(false);
  const [panning, setPanning] = useState(false);
  const [previewSize, setPreviewSize] = useState<PreviewSize | null>(null);
  const [viewportSize, setViewportSize] = useState<PreviewSize>({
    width: 0,
    height: 0,
  });
  const dialogRef = useRef<HTMLDivElement>(null);
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  const viewportRef = useRef<HTMLDivElement>(null);
  const panStartRef = useRef<PanStart | null>(null);
  const titleId = useId();
  const descriptionId = useId();
  const splitId = useId();

  const hasOriginal = Boolean(originalPreview);
  const hasResult = Boolean(resultPreview);
  const mode = resolveInspectorMode(
    peekOriginal && hasOriginal ? "original" : requestedMode,
    hasOriginal,
    hasResult,
  );
  const normalizedColor = normalizePreviewColor(customColor);
  const previewStyle = {
    "--result-inspector-custom-color": normalizedColor,
  } as CSSProperties;
  const previewLayout = previewSize
    ? fitPreviewLayout(
        previewSize.width,
        previewSize.height,
        viewportSize.width,
        viewportSize.height,
        zoom,
      )
    : null;
  const pannable = previewLayout?.overflows ?? false;

  useEffect(() => {
    const previouslyFocused =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    closeButtonRef.current?.focus();
    return () => {
      document.body.style.overflow = previousOverflow;
      previouslyFocused?.focus();
    };
  }, [item.id]);

  useEffect(() => {
    const viewport = viewportRef.current;
    if (!viewport) return;
    const updateSize = () => {
      setViewportSize({
        width: viewport.clientWidth,
        height: viewport.clientHeight,
      });
    };
    updateSize();
    const observer = new ResizeObserver(updateSize);
    observer.observe(viewport);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        onClose();
        return;
      }

      const target = event.target;
      const inInput =
        target instanceof HTMLElement &&
        (target.isContentEditable ||
          ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName));

      if (!inInput) {
        if (event.key === "+" || event.key === "=") {
          event.preventDefault();
          setZoom((current) => stepInspectorZoom(current, 1));
          return;
        }
        if (event.key === "-" || event.key === "_") {
          event.preventDefault();
          setZoom((current) => stepInspectorZoom(current, -1));
          return;
        }
        if (event.key === "0") {
          event.preventDefault();
          setZoom(DEFAULT_INSPECTOR_ZOOM);
          setSplitPosition(DEFAULT_SPLIT_POSITION);
          viewportRef.current?.scrollTo({ left: 0, top: 0 });
          return;
        }
        if (event.key === "1" && hasOriginal) {
          event.preventDefault();
          setRequestedMode("original");
          return;
        }
        if (event.key === "2" && hasResult) {
          event.preventDefault();
          setRequestedMode("result");
          return;
        }
        if (event.key === "3" && hasOriginal && hasResult) {
          event.preventDefault();
          setRequestedMode("split");
          return;
        }
        if (
          event.code === "Space" &&
          hasOriginal &&
          !(target instanceof HTMLButtonElement)
        ) {
          event.preventDefault();
          setPeekOriginal(true);
          return;
        }
      }

      if (event.key !== "Tab" || !dialogRef.current) return;
      const focusable = Array.from(
        dialogRef.current.querySelectorAll<HTMLElement>(
          'button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])',
        ),
      ).filter((element) => !element.hasAttribute("hidden"));
      if (!focusable.length) return;

      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (
        event.shiftKey &&
        (document.activeElement === first ||
          document.activeElement === dialogRef.current)
      ) {
        event.preventDefault();
        last.focus();
      } else if (
        !event.shiftKey &&
        (document.activeElement === last ||
          document.activeElement === dialogRef.current)
      ) {
        event.preventDefault();
        first.focus();
      }
    }

    function handleKeyUp(event: KeyboardEvent) {
      if (event.code === "Space") {
        setPeekOriginal(false);
      }
    }

    document.addEventListener("keydown", handleKeyDown);
    document.addEventListener("keyup", handleKeyUp);
    return () => {
      document.removeEventListener("keydown", handleKeyDown);
      document.removeEventListener("keyup", handleKeyUp);
    };
  }, [hasOriginal, hasResult, onClose]);

  function handleViewportWheel(event: ReactWheelEvent<HTMLDivElement>) {
    if (!event.ctrlKey && !event.metaKey) return;
    event.preventDefault();
    const direction = event.deltaY < 0 ? 1 : -1;
    updateZoom(stepInspectorZoom(zoom, direction));
  }

  function updateZoom(value: number) {
    const next = clampInspectorZoom(value);
    setZoom(next);
    if (next <= 100) viewportRef.current?.scrollTo({ left: 0, top: 0 });
  }

  function resetView() {
    setZoom(DEFAULT_INSPECTOR_ZOOM);
    setSplitPosition(DEFAULT_SPLIT_POSITION);
    viewportRef.current?.scrollTo({ left: 0, top: 0 });
  }

  function beginPan(event: ReactPointerEvent<HTMLDivElement>) {
    if (event.button !== 0 || !pannable) return;
    const viewport = event.currentTarget;
    panStartRef.current = {
      pointerId: event.pointerId,
      x: event.clientX,
      y: event.clientY,
      scrollLeft: viewport.scrollLeft,
      scrollTop: viewport.scrollTop,
    };
    viewport.setPointerCapture(event.pointerId);
    setPanning(true);
  }

  function movePan(event: ReactPointerEvent<HTMLDivElement>) {
    const start = panStartRef.current;
    if (!start || start.pointerId !== event.pointerId) return;
    event.currentTarget.scrollLeft =
      start.scrollLeft - (event.clientX - start.x);
    event.currentTarget.scrollTop = start.scrollTop - (event.clientY - start.y);
  }

  function endPan(event: ReactPointerEvent<HTMLDivElement>) {
    const start = panStartRef.current;
    if (!start || start.pointerId !== event.pointerId) return;
    panStartRef.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
    setPanning(false);
  }

  function moveSplitFromPointer(event: ReactPointerEvent<HTMLButtonElement>) {
    const frame = event.currentTarget.parentElement;
    if (!frame) return;
    const bounds = frame.getBoundingClientRect();
    if (bounds.width <= 0) return;
    const percentage = ((event.clientX - bounds.left) / bounds.width) * 100;
    setSplitPosition(clampSplitPosition(percentage));
  }

  function beginSplitDrag(event: ReactPointerEvent<HTMLButtonElement>) {
    if (event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    event.currentTarget.setPointerCapture(event.pointerId);
    moveSplitFromPointer(event);
  }

  function dragSplit(event: ReactPointerEvent<HTMLButtonElement>) {
    event.stopPropagation();
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      moveSplitFromPointer(event);
    }
  }

  function endSplitDrag(event: ReactPointerEvent<HTMLButtonElement>) {
    event.stopPropagation();
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  }

  function adjustSplitWithKeyboard(
    event: ReactKeyboardEvent<HTMLButtonElement>,
  ) {
    let next: number | null = null;
    if (event.key === "ArrowLeft" || event.key === "ArrowDown") {
      next = splitPosition - (event.shiftKey ? 10 : 1);
    } else if (event.key === "ArrowRight" || event.key === "ArrowUp") {
      next = splitPosition + (event.shiftKey ? 10 : 1);
    } else if (event.key === "Home") {
      next = 0;
    } else if (event.key === "End") {
      next = 100;
    }
    if (next === null) return;
    event.preventDefault();
    event.stopPropagation();
    setSplitPosition(clampSplitPosition(next));
  }

  function recordPreviewSize(event: SyntheticEvent<HTMLImageElement>) {
    const image = event.currentTarget;
    if (image.naturalWidth > 0 && image.naturalHeight > 0) {
      setPreviewSize({
        width: image.naturalWidth,
        height: image.naturalHeight,
      });
    }
  }

  function renderPreview() {
    if (!hasOriginal && !hasResult) {
      return (
        <div className="result-inspector-empty">
          <ImageIcon size={30} />
          <strong>No preview available</strong>
          <span>
            {loading
              ? "Preparing a bounded local preview…"
              : "The full-resolution file has not crossed into the interface."}
          </span>
        </div>
      );
    }

    if (mode === "original" && originalPreview) {
      return (
        <img
          className="result-inspector-image result-inspector-base-image"
          src={originalPreview}
          alt={`Original preview of ${item.name}`}
          draggable={false}
          onLoad={recordPreviewSize}
        />
      );
    }

    if (mode === "result" && resultPreview) {
      return (
        <img
          className="result-inspector-image result-inspector-base-image"
          src={resultPreview}
          alt={`Result preview of ${item.name}`}
          draggable={false}
          onLoad={recordPreviewSize}
        />
      );
    }

    if (originalPreview && resultPreview) {
      return (
        <>
          <img
            className="result-inspector-image result-inspector-base-image"
            src={resultPreview}
            alt=""
            draggable={false}
            onLoad={recordPreviewSize}
          />
          <img
            className="result-inspector-image result-inspector-overlay-image result-inspector-original-layer"
            src={originalPreview}
            alt=""
            draggable={false}
            style={{
              clipPath: `inset(0 ${100 - splitPosition}% 0 0)`,
            }}
          />
          <span className="result-inspector-side-label original">Original</span>
          <span className="result-inspector-side-label result">Result</span>
          <button
            type="button"
            className="result-inspector-divider"
            style={{ left: `${splitPosition}%` }}
            role="slider"
            aria-label="Comparison divider"
            aria-orientation="horizontal"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={splitPosition}
            aria-valuetext={`${splitPosition}% original`}
            onPointerDown={beginSplitDrag}
            onPointerMove={dragSplit}
            onPointerUp={endSplitDrag}
            onPointerCancel={endSplitDrag}
            onKeyDown={adjustSplitWithKeyboard}
          />
        </>
      );
    }

    return null;
  }

  return (
    <div
      className="result-inspector-backdrop"
      onMouseDown={(event) => {
        if (event.currentTarget === event.target) onClose();
      }}
    >
      <div
        className="result-inspector"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={descriptionId}
        tabIndex={-1}
        ref={dialogRef}
      >
        <header className="result-inspector-header">
          <div className="result-inspector-title">
            <p>Result inspector</p>
            <h2 id={titleId} title={item.inputPath}>
              {item.name}
            </h2>
            <span id={descriptionId}>
              {item.engineLabel}
              {item.strength === undefined
                ? ""
                : ` · Strength ${item.strength}`}
              {item.outputMeta ? ` · ${item.outputMeta}` : ""}
            </span>
          </div>
          <div className="result-inspector-header-actions">
            <button
              className="button secondary"
              type="button"
              onClick={onReveal}
              disabled={!item.outputPath}
              title={item.outputPath}
            >
              <FolderOpen size={16} /> Reveal output
            </button>
            <button
              className="button secondary"
              type="button"
              onClick={onReprocess}
              disabled={loading || reprocessDisabled}
            >
              <RotateCcw size={16} /> Reprocess
            </button>
            <button
              className="result-inspector-close"
              type="button"
              onClick={onClose}
              aria-label="Close result inspector"
              ref={closeButtonRef}
            >
              <X size={20} />
            </button>
          </div>
        </header>

        <div className="result-inspector-toolbar">
          <div
            className="result-inspector-segmented"
            role="group"
            aria-label="Preview mode"
          >
            {MODE_OPTIONS.map((option) => {
              const disabled =
                (option.value === "original" && !hasOriginal) ||
                (option.value === "result" && !hasResult) ||
                (option.value === "split" && !(hasOriginal && hasResult));
              const Icon =
                option.value === "original"
                  ? ImageIcon
                  : option.value === "result"
                    ? Eye
                    : Columns2;
              return (
                <button
                  type="button"
                  key={option.value}
                  aria-pressed={mode === option.value}
                  disabled={disabled}
                  title={`${option.label} view (${option.value === "original" ? "1" : option.value === "result" ? "2" : "3"})`}
                  onClick={() => setRequestedMode(option.value)}
                >
                  <Icon size={14} /> {option.label}
                </button>
              );
            })}
          </div>

          <fieldset className="result-inspector-surfaces">
            <legend>Preview background</legend>
            {SURFACE_OPTIONS.map((option) => (
              <button
                type="button"
                key={option.value}
                className={`result-inspector-surface-choice ${option.value}`}
                aria-pressed={surface === option.value}
                onClick={() => setSurface(option.value)}
                title={`${option.label} preview background`}
              >
                <span aria-hidden="true" />
                <span className="result-inspector-visually-hidden">
                  {option.label}
                </span>
              </button>
            ))}
            <label className="result-inspector-color">
              <span className="result-inspector-visually-hidden">
                Custom preview background color
              </span>
              <input
                type="color"
                value={normalizedColor}
                onChange={(event) => {
                  setCustomColor(event.target.value);
                  setSurface("custom");
                }}
              />
            </label>
          </fieldset>

          <div className="result-inspector-zoom">
            <button
              type="button"
              aria-label="Zoom out"
              disabled={zoom <= MIN_INSPECTOR_ZOOM}
              onClick={() => updateZoom(stepInspectorZoom(zoom, -1))}
            >
              <ZoomOut size={15} />
            </button>
            <label>
              <span className="result-inspector-visually-hidden">
                Preview zoom
              </span>
              <input
                type="range"
                min={MIN_INSPECTOR_ZOOM}
                max={MAX_INSPECTOR_ZOOM}
                step={5}
                value={zoom}
                onChange={(event) => updateZoom(Number(event.target.value))}
              />
            </label>
            <output aria-live="off">{zoom}%</output>
            <button
              type="button"
              aria-label="Zoom in"
              disabled={zoom >= MAX_INSPECTOR_ZOOM}
              onClick={() => updateZoom(stepInspectorZoom(zoom, 1))}
            >
              <ZoomIn size={15} />
            </button>
            <button
              className="result-inspector-reset"
              type="button"
              onClick={resetView}
            >
              Reset
            </button>
          </div>
        </div>

        <div
          className={`result-inspector-viewport surface-${surface}${
            pannable ? " pannable" : ""
          }${panning ? " panning" : ""}`}
          style={previewStyle}
          ref={viewportRef}
          onPointerDown={beginPan}
          onPointerMove={movePan}
          onPointerUp={endPan}
          onPointerCancel={endPan}
          onWheel={handleViewportWheel}
          aria-label={`${mode} preview of ${item.name}`}
          tabIndex={0}
        >
          <div
            className="result-inspector-stage"
            style={
              previewLayout && previewLayout.width > 0
                ? {
                    width: `${Math.max(viewportSize.width, previewLayout.width)}px`,
                    height: `${Math.max(viewportSize.height, previewLayout.height)}px`,
                  }
                : undefined
            }
          >
            <div
              className={`result-inspector-frame${
                hasOriginal || hasResult ? "" : " no-preview"
              }`}
              style={
                previewLayout && previewLayout.width > 0
                  ? {
                      width: `${previewLayout.width}px`,
                      height: `${previewLayout.height}px`,
                    }
                  : undefined
              }
            >
              {renderPreview()}
            </div>
          </div>
          {loading && (
            <div className="result-inspector-loading" role="status">
              <LoaderCircle size={18} className="spin" /> Preparing preview…
            </div>
          )}
        </div>

        {mode === "split" && hasOriginal && hasResult && (
          <div className="result-inspector-split-control">
            <label htmlFor={splitId}>
              Comparison position
              <output htmlFor={splitId}>{splitPosition}%</output>
            </label>
            <input
              id={splitId}
              type="range"
              min={0}
              max={100}
              step={1}
              value={splitPosition}
              onChange={(event) =>
                setSplitPosition(clampSplitPosition(Number(event.target.value)))
              }
            />
          </div>
        )}

        <footer className="result-inspector-footer">
          <p>
            {item.outputDescription ??
              "Checker, white, black, and custom colors are previews only. The saved file remains a transparent PNG."}
          </p>
          <span className="result-inspector-shortcuts">
            Keys: 1/2/3 view · +/−/0 zoom · Space peek original · Esc close
          </span>
          {error && (
            <div className="result-inspector-error" role="alert">
              <AlertCircle size={15} /> {error}
            </div>
          )}
        </footer>
      </div>
    </div>
  );
}

export default ResultInspector;
