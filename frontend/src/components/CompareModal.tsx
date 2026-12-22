"use client";

import { useEffect, useRef, useState } from "react";
import { RotateCcw, X, ZoomIn, ZoomOut } from "lucide-react";
import { GroupItem, mediaUrl } from "@/lib/api";
import { basename, formatBytes } from "@/lib/format";

interface CompareModalProps {
  left: GroupItem;
  right: GroupItem;
  onClose: () => void;
}

export function CompareModal({ left, right, onClose }: CompareModalProps) {
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const dragRef = useRef<{ active: boolean; startX: number; startY: number; origX: number; origY: number }>({
    active: false,
    startX: 0,
    startY: 0,
    origX: 0,
    origY: 0,
  });

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const handleWheel = (e: React.WheelEvent) => {
    e.preventDefault();
    setZoom((z) => Math.min(5, Math.max(0.5, Number((z + (e.deltaY < 0 ? 0.25 : -0.25)).toFixed(2)))));
  };

  const handlePointerDown = (e: React.PointerEvent) => {
    dragRef.current = { active: true, startX: e.clientX, startY: e.clientY, origX: pan.x, origY: pan.y };
  };

  const handlePointerMove = (e: React.PointerEvent) => {
    if (!dragRef.current.active) return;
    setPan({
      x: dragRef.current.origX + (e.clientX - dragRef.current.startX),
      y: dragRef.current.origY + (e.clientY - dragRef.current.startY),
    });
  };

  const handlePointerUp = () => {
    dragRef.current.active = false;
  };

  const resetView = () => {
    setZoom(1);
    setPan({ x: 0, y: 0 });
  };

  const renderPane = (item: GroupItem, label: string) => (
    <div className="flex flex-col flex-1 min-w-0 min-h-0 bg-black/70 border border-vault-border rounded-xl overflow-hidden">
      <div className="flex items-center justify-between px-3 py-2 bg-vault-surface border-b border-vault-border text-xs gap-2">
        <span className="font-semibold truncate">
          {label}: {basename(item.file_path)}
        </span>
        <span className="text-slate-400 shrink-0">
          {item.width || 0}×{item.height || 0} · {formatBytes(item.file_size)} · {item.format || "?"}
        </span>
      </div>
      <div
        className="flex-1 overflow-hidden relative flex items-center justify-center cursor-grab active:cursor-grabbing select-none"
        onWheel={handleWheel}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerLeave={handlePointerUp}
      >
        {item.media_type === "VIDEO" ? (
          <video
            src={mediaUrl(item.original_url)}
            poster={mediaUrl(item.thumbnail_url)}
            controls
            preload="metadata"
            className="max-w-full max-h-full object-contain"
          />
        ) : (
          <img
            src={mediaUrl(item.original_url)}
            alt={basename(item.file_path)}
            draggable={false}
            className="max-w-full max-h-full object-contain pointer-events-none transition-transform duration-75"
            style={{ transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})` }}
          />
        )}
      </div>
    </div>
  );

  return (
    <div className="fixed inset-0 z-50 bg-black/85 flex flex-col p-3 md:p-6 gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2 bg-vault-surface border border-vault-border rounded-xl px-4 py-2.5">
        <div className="text-sm font-semibold">Synchronized Side-by-Side Comparison</div>
        <div className="flex items-center gap-2">
          <button
            onClick={() => setZoom((z) => Math.max(0.5, Number((z - 0.25).toFixed(2))))}
            className="p-1.5 rounded-lg bg-vault-card hover:bg-vault-border text-slate-200"
            title="Zoom out"
          >
            <ZoomOut className="w-4 h-4" />
          </button>
          <span className="text-xs font-mono w-12 text-center">{Math.round(zoom * 100)}%</span>
          <button
            onClick={() => setZoom((z) => Math.min(5, Number((z + 0.25).toFixed(2))))}
            className="p-1.5 rounded-lg bg-vault-card hover:bg-vault-border text-slate-200"
            title="Zoom in"
          >
            <ZoomIn className="w-4 h-4" />
          </button>
          <button
            onClick={resetView}
            className="p-1.5 rounded-lg bg-vault-card hover:bg-vault-border text-slate-200"
            title="Reset zoom & pan"
          >
            <RotateCcw className="w-4 h-4" />
          </button>
          <button
            onClick={onClose}
            className="p-1.5 rounded-lg bg-vault-danger/20 hover:bg-vault-danger/30 text-red-300"
            title="Close (Esc)"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      </div>

      <div className="flex-1 min-h-0 flex flex-col md:flex-row gap-3">
        {renderPane(left, "Original / A")}
        {renderPane(right, "Candidate / B")}
      </div>
    </div>
  );
}
