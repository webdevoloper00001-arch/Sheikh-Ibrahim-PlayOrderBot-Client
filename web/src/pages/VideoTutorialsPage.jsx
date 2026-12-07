import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import {
  PlayCircle,
  Plus,
  Edit3,
  Trash2,
  ArrowUp,
  ArrowDown,
  RefreshCw,
  Search,
  ExternalLink,
  CheckCircle2,
  EyeOff,
  Film,
  Link as LinkIcon,
  FileVideo,
  Upload,
  AlertCircle,
} from 'lucide-react';
import { Card, CardBody } from '../components/common/Card';
import { Table, TableHead, TableBody, TableRow, TableCell } from '../components/common/Table';
import { Badge } from '../components/common/Badge';
import { Button } from '../components/common/Button';
import { Input } from '../components/common/Input';
import { Modal } from '../components/common/Modal';
import { AlertBanner } from '../components/common/AlertBanner';
import { LoadingSpinner } from '../components/common/LoadingSpinner';
import { apiClient, getSessionToken, getCsrfToken, resolveApiUrl, API_BASE_URL } from '../api/client';

const MAX_VIDEO_UPLOAD_BYTES = 50 * 1024 * 1024; // 50 MB Telegram Bot API limit

function formatFileSize(bytes) {
  const n = Number(bytes || 0);
  if (!n || n <= 0) return '0 B';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
}

function titleFromFilename(name = '') {
  const base = String(name).replace(/\.[^/.]+$/, '');
  const clean = base.replace(/[_-]+/g, ' ').replace(/\s+/g, ' ').trim();
  if (!clean) return '';
  return clean === clean.toLowerCase()
    ? clean.replace(/\b\w/g, (ch) => ch.toUpperCase())
    : clean;
}

const EMPTY_FORM = {
  title: '',
  description: '',
  video_url: '',
  file_id: '',
  display_order: '',
  is_active: true,
};

export function VideoTutorialsPage() {
  const [tutorials, setTutorials] = useState([]);
  const [counts, setCounts] = useState({ total: 0, active: 0, inactive: 0 });
  const [isLoading, setIsLoading] = useState(true);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isReordering, setIsReordering] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [error, setError] = useState(null);
  const [successMsg, setSuccessMsg] = useState(null);

  // Create / Edit modal state
  const [isFormOpen, setIsFormOpen] = useState(false);
  const [editingItem, setEditingItem] = useState(null);
  const [formState, setFormState] = useState(EMPTY_FORM);
  const [formError, setFormError] = useState(null);

  // Local device video upload state
  const fileInputRef = useRef(null);
  const [selectedVideoFile, setSelectedVideoFile] = useState(null);
  const [isUploadingVideo, setIsUploadingVideo] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [uploadMeta, setUploadMeta] = useState(null);
  const [uploadError, setUploadError] = useState(null);

  // Remove confirmation modal
  const [deleteTarget, setDeleteTarget] = useState(null);

  const fetchTutorials = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const res = await apiClient('/api/admin/video-tutorials');
      if (res && res.success) {
        const list = Array.isArray(res.tutorials) ? res.tutorials : [];
        setTutorials(list);
        const activeCount = typeof res.active_count === 'number'
          ? res.active_count
          : list.filter((t) => t.is_active).length;
        setCounts({
          total: list.length,
          active: activeCount,
          inactive: Math.max(0, list.length - activeCount),
        });
      } else {
        setError(res?.message || 'Failed to load video tutorials.');
      }
    } catch (err) {
      console.error('Failed to fetch video tutorials:', err);
      setError(err?.message || 'Unable to connect to video tutorials service.');
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchTutorials();
  }, [fetchTutorials]);

  const filteredTutorials = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return tutorials;
    return tutorials.filter((t) => {
      const title = String(t.title || '').toLowerCase();
      const desc = String(t.description || '').toLowerCase();
      const url = String(t.video_url || '').toLowerCase();
      const fid = String(t.file_id || '').toLowerCase();
      return title.includes(q) || desc.includes(q) || url.includes(q) || fid.includes(q);
    });
  }, [tutorials, searchQuery]);

  const resetUploadState = () => {
    setSelectedVideoFile(null);
    setIsUploadingVideo(false);
    setUploadProgress(0);
    setUploadMeta(null);
    setUploadError(null);
    if (fileInputRef.current) {
      fileInputRef.current.value = '';
    }
  };

  const openCreateModal = () => {
    setEditingItem(null);
    const nextOrder = tutorials.length > 0
      ? Math.max(...tutorials.map((t) => Number(t.display_order) || 0)) + 1
      : 1;
    setFormState({ ...EMPTY_FORM, display_order: String(nextOrder) });
    setFormError(null);
    resetUploadState();
    setIsFormOpen(true);
  };

  const openEditModal = (item) => {
    setEditingItem(item);
    setFormState({
      title: item.title || '',
      description: item.description || '',
      video_url: item.video_url || '',
      file_id: item.file_id || '',
      display_order: item.display_order != null ? String(item.display_order) : '',
      is_active: Boolean(item.is_active),
    });
    setFormError(null);
    resetUploadState();
    setIsFormOpen(true);
  };

  const uploadLocalVideoFile = async (file) => {
    if (!file) return;
    setUploadError(null);
    setUploadMeta(null);

    if (file.size === 0) {
      setUploadError('Selected video file is empty (0 bytes).');
      return;
    }
    if (file.size > MAX_VIDEO_UPLOAD_BYTES) {
      setUploadError('Video file exceeds the 50 MB Telegram Bot API upload limit. Please compress the video or paste an external Video URL.');
      return;
    }

    // Pre-fill Tutorial Title from filename if currently empty
    const derivedTitle = titleFromFilename(file.name);
    if (derivedTitle) {
      setFormState((prev) => (prev.title.trim() ? prev : { ...prev, title: derivedTitle }));
    }

    setIsUploadingVideo(true);
    setUploadProgress(5);

    try {
      const formData = new FormData();
      formData.append('video', file, file.name);

      const token = getSessionToken();
      const csrfToken = getCsrfToken();

      const data = await new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open('POST', resolveApiUrl('/api/admin/video-tutorials/upload'), true);
        xhr.withCredentials = !API_BASE_URL;
        if (token) {
          xhr.setRequestHeader('Authorization', `Bearer ${token}`);
        }
        if (csrfToken) {
          xhr.setRequestHeader('X-CSRF-Token', csrfToken);
        }

        xhr.upload.onprogress = (evt) => {
          if (evt.lengthComputable && evt.total > 0) {
            const pct = Math.min(95, Math.max(5, Math.round((evt.loaded / evt.total) * 95)));
            setUploadProgress(pct);
          }
        };

        xhr.onload = () => {
          let parsed = {};
          try {
            parsed = JSON.parse(xhr.responseText || '{}');
          } catch {
            parsed = {};
          }
          if (xhr.status === 403 && parsed.error === 'password_verification_required') {
            try {
              window.dispatchEvent(new CustomEvent('admin:password_required'));
            } catch {
              // ignore
            }
          }
          if (xhr.status >= 200 && xhr.status < 300 && (parsed.ok || parsed.success) && parsed.file_id) {
            resolve(parsed);
          } else {
            reject(new Error(parsed.message || `Upload failed with HTTP ${xhr.status}`));
          }
        };

        xhr.onerror = () => {
          reject(new Error('Network error while uploading video file. Please check your connection and retry.'));
        };

        xhr.ontimeout = () => {
          reject(new Error('Video upload timed out. Please try a smaller file or check your connection.'));
        };
        xhr.timeout = 180000;

        xhr.send(formData);
      });

      setUploadProgress(100);
      setUploadMeta({
        filename: data.filename || file.name,
        file_size: data.file_size || file.size,
        duration: data.duration,
        file_id: data.file_id,
      });
      setFormState((prev) => ({
        ...prev,
        file_id: data.file_id,
        title: prev.title.trim() ? prev.title : (data.suggested_title || derivedTitle || prev.title),
      }));
    } catch (err) {
      setUploadError(err?.message || 'Failed to upload video file to Telegram.');
    } finally {
      setIsUploadingVideo(false);
    }
  };

  const handleDeviceFileSelected = (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setSelectedVideoFile(file);
    uploadLocalVideoFile(file);
  };

  const handleSaveTutorial = async (e) => {
    e.preventDefault();
    setFormError(null);

    const cleanTitle = formState.title.trim();
    const cleanUrl = formState.video_url.trim();
    const cleanFileId = formState.file_id.trim();

    if (cleanTitle.length < 2) {
      setFormError('Tutorial title must be at least 2 characters.');
      return;
    }
    if (!cleanUrl && !cleanFileId) {
      setFormError('Please provide either a Video URL or a Telegram Video File ID.');
      return;
    }
    if (cleanUrl && !/^https?:\/\//i.test(cleanUrl)) {
      setFormError('Video URL must start with http:// or https://.');
      return;
    }

    const payload = {
      title: cleanTitle,
      description: formState.description.trim(),
      video_url: cleanUrl,
      file_id: cleanFileId,
      is_active: Boolean(formState.is_active),
    };
    if (formState.display_order !== '' && !Number.isNaN(Number(formState.display_order))) {
      payload.display_order = Math.max(0, parseInt(formState.display_order, 10));
    }

    setIsSubmitting(true);
    try {
      if (editingItem) {
        const res = await apiClient(`/api/admin/video-tutorials/${encodeURIComponent(editingItem.id)}`, {
          method: 'PUT',
          body: JSON.stringify(payload),
        });
        if (!res || !res.success) {
          throw new Error(res?.message || 'Failed to update video tutorial.');
        }
        setSuccessMsg(`Updated "${cleanTitle}". Changes are now live in the Telegram bot Help menu.`);
      } else {
        const res = await apiClient('/api/admin/video-tutorials', {
          method: 'POST',
          body: JSON.stringify(payload),
        });
        if (!res || !res.success) {
          throw new Error(res?.message || 'Failed to create video tutorial.');
        }
        setSuccessMsg(`Added "${cleanTitle}". It is now available in the Telegram bot Help menu.`);
      }
      setIsFormOpen(false);
      await fetchTutorials();
    } catch (err) {
      setFormError(err?.message || 'Failed to save video tutorial.');
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleToggleActive = async (item) => {
    setError(null);
    setSuccessMsg(null);
    try {
      const nextState = !item.is_active;
      const res = await apiClient(`/api/admin/video-tutorials/${encodeURIComponent(item.id)}/toggle`, {
        method: 'POST',
        body: JSON.stringify({ is_active: nextState }),
      });
      if (!res || !res.success) {
        throw new Error(res?.message || 'Failed to toggle video tutorial status.');
      }
      setSuccessMsg(`"${item.title}" is now ${nextState ? 'active in the bot' : 'hidden from users'}.`);
      await fetchTutorials();
    } catch (err) {
      setError(err?.message || 'Failed to toggle tutorial status.');
    }
  };

  const handleMove = async (index, direction) => {
    const swapIdx = index + direction;
    if (swapIdx < 0 || swapIdx >= tutorials.length) return;

    const reordered = [...tutorials];
    const [moved] = reordered.splice(index, 1);
    reordered.splice(swapIdx, 0, moved);
    const orderedIds = reordered.map((t) => t.id);

    setIsReordering(true);
    setError(null);
    try {
      const res = await apiClient('/api/admin/video-tutorials/reorder', {
        method: 'PUT',
        body: JSON.stringify({ ordered_ids: orderedIds }),
      });
      if (!res || !res.success) {
        throw new Error(res?.message || 'Failed to reorder video tutorials.');
      }
      setTutorials(Array.isArray(res.tutorials) ? res.tutorials : reordered);
      setSuccessMsg('Tutorial order updated and synced to the live bot.');
    } catch (err) {
      setError(err?.message || 'Failed to save new tutorial order.');
    } finally {
      setIsReordering(false);
    }
  };

  const handleConfirmDelete = async () => {
    if (!deleteTarget) return;
    setIsSubmitting(true);
    setError(null);
    try {
      const res = await apiClient(`/api/admin/video-tutorials/${encodeURIComponent(deleteTarget.id)}`, {
        method: 'DELETE',
      });
      if (!res || !res.success) {
        throw new Error(res?.message || 'Failed to remove video tutorial.');
      }
      setSuccessMsg(`Removed "${deleteTarget.title}" from the bot Help menu (archived safely in storage).`);
      setDeleteTarget(null);
      await fetchTutorials();
    } catch (err) {
      setError(err?.message || 'Failed to remove video tutorial.');
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Page Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-slate-900 tracking-tight flex items-center gap-2">
            <PlayCircle className="w-5 h-5 text-brand-600" />
            Video Tutorials
          </h2>
          <p className="text-xs text-slate-500 mt-1">
            Manage interactive video tutorials displayed dynamically in the Telegram bot&apos;s Help &amp; Video Tutorial menu.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            variant="ghost"
            icon={RefreshCw}
            onClick={fetchTutorials}
            disabled={isLoading}
          >
            Refresh
          </Button>
          <Button
            size="sm"
            variant="primary"
            icon={Plus}
            onClick={openCreateModal}
          >
            Add Video Tutorial
          </Button>
        </div>
      </div>

      {/* Summary Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 sm:gap-4">
        <Card className="border-slate-200">
          <CardBody className="p-4">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-slate-500">Total Tutorials</span>
              <Film className="w-4 h-4 text-slate-400" />
            </div>
            <p className="text-2xl font-bold text-slate-900 mt-1">{counts.total}</p>
            <span className="text-[11px] text-slate-400">Configured video guides</span>
          </CardBody>
        </Card>

        <Card className="border-emerald-200 bg-emerald-50/20">
          <CardBody className="p-4">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-emerald-700">Active in Bot</span>
              <CheckCircle2 className="w-4 h-4 text-emerald-500" />
            </div>
            <p className="text-2xl font-bold text-emerald-900 mt-1">{counts.active}</p>
            <span className="text-[11px] text-emerald-600">Visible under Help &amp; Tutorials</span>
          </CardBody>
        </Card>

        <Card className="border-amber-200 bg-amber-50/20">
          <CardBody className="p-4">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-amber-700">Disabled / Hidden</span>
              <EyeOff className="w-4 h-4 text-amber-500" />
            </div>
            <p className="text-2xl font-bold text-amber-900 mt-1">{counts.inactive}</p>
            <span className="text-[11px] text-amber-600">Drafts or temporarily hidden</span>
          </CardBody>
        </Card>
      </div>

      {/* Alerts */}
      {error && (
        <AlertBanner
          variant="error"
          title="Video Tutorials Error"
          message={error}
          onClose={() => setError(null)}
        />
      )}
      {successMsg && (
        <AlertBanner
          variant="success"
          title="Updated"
          message={successMsg}
          onClose={() => setSuccessMsg(null)}
        />
      )}

      {/* Search & Table */}
      <Card>
        <div className="p-4 border-b border-slate-100 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="relative flex-1 max-w-md">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              placeholder="Search tutorials by title, description, URL, or File ID..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="w-full pl-9 pr-3 py-1.5 text-xs rounded-md border border-slate-200 focus:outline-none focus:border-brand-500 focus:ring-1 focus:ring-brand-500"
            />
          </div>
          <span className="text-xs text-slate-400 font-medium">
            {filteredTutorials.length} {filteredTutorials.length === 1 ? 'tutorial' : 'tutorials'}
          </span>
        </div>

        {isLoading ? (
          <div className="py-16 flex justify-center">
            <LoadingSpinner size="lg" text="Loading video tutorials..." />
          </div>
        ) : filteredTutorials.length === 0 ? (
          <div className="p-12 text-center text-slate-500">
            <PlayCircle className="w-10 h-10 text-slate-300 mx-auto mb-3" />
            <p className="text-sm font-semibold text-slate-700">No Video Tutorials Configured</p>
            <p className="text-xs text-slate-500 mt-1 max-w-md mx-auto">
              Add video tutorials here to dynamically populate tutorial buttons in the Telegram bot&apos;s Help section. Until tutorials are added, the bot automatically uses its built-in fallback tutorials.
            </p>
            <div className="mt-4">
              <Button size="sm" variant="primary" icon={Plus} onClick={openCreateModal}>
                Add First Video Tutorial
              </Button>
            </div>
          </div>
        ) : (
          <Table>
            <TableHead>
              <tr>
                <TableCell isHeader>Order</TableCell>
                <TableCell isHeader>Title &amp; Description</TableCell>
                <TableCell isHeader>Video Source</TableCell>
                <TableCell isHeader>Status</TableCell>
                <TableCell isHeader className="text-right">Actions</TableCell>
              </tr>
            </TableHead>
            <TableBody>
              {filteredTutorials.map((item, idx) => {
                const fullIndex = tutorials.findIndex((t) => t.id === item.id);
                return (
                  <TableRow key={item.id} className="hover:bg-slate-50/50">
                    <TableCell className="whitespace-nowrap">
                      <div className="flex items-center gap-1.5">
                        <span className="font-mono text-xs font-bold text-slate-700 w-6 text-center">
                          #{item.display_order ?? idx + 1}
                        </span>
                        {!searchQuery.trim() && (
                          <div className="flex flex-col gap-0.5">
                            <button
                              type="button"
                              onClick={() => handleMove(fullIndex, -1)}
                              disabled={fullIndex <= 0 || isReordering}
                              title="Move up"
                              className="p-0.5 rounded text-slate-400 hover:text-slate-800 hover:bg-slate-100 disabled:opacity-30"
                            >
                              <ArrowUp className="w-3.5 h-3.5" />
                            </button>
                            <button
                              type="button"
                              onClick={() => handleMove(fullIndex, 1)}
                              disabled={fullIndex >= tutorials.length - 1 || isReordering}
                              title="Move down"
                              className="p-0.5 rounded text-slate-400 hover:text-slate-800 hover:bg-slate-100 disabled:opacity-30"
                            >
                              <ArrowDown className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        )}
                      </div>
                    </TableCell>

                    <TableCell>
                      <div className="font-semibold text-xs text-slate-900">{item.title}</div>
                      {item.description && (
                        <p className="text-[11px] text-slate-500 mt-0.5 line-clamp-2 max-w-md">
                          {item.description}
                        </p>
                      )}
                    </TableCell>

                    <TableCell className="text-xs">
                      <div className="space-y-1">
                        {item.video_url && (
                          <a
                            href={item.video_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex items-center gap-1 text-brand-600 hover:text-brand-700 font-medium max-w-xs truncate"
                            title={item.video_url}
                          >
                            <LinkIcon className="w-3 h-3 shrink-0" />
                            <span className="truncate">{item.video_url}</span>
                            <ExternalLink className="w-3 h-3 shrink-0" />
                          </a>
                        )}
                        {item.file_id && (
                          <div className="inline-flex items-center gap-1 text-[11px] font-mono text-indigo-700 bg-indigo-50 border border-indigo-200 px-1.5 py-0.5 rounded max-w-xs truncate" title={item.file_id}>
                            <FileVideo className="w-3 h-3 shrink-0" />
                            <span className="truncate">File ID: {item.file_id}</span>
                          </div>
                        )}
                      </div>
                    </TableCell>

                    <TableCell>
                      <button
                        type="button"
                        onClick={() => handleToggleActive(item)}
                        title="Click to toggle visibility in bot"
                        className="focus:outline-none"
                      >
                        <Badge variant={item.is_active ? 'success' : 'neutral'} dot>
                          {item.is_active ? 'Active' : 'Disabled'}
                        </Badge>
                      </button>
                    </TableCell>

                    <TableCell className="text-right whitespace-nowrap">
                      <div className="flex items-center justify-end gap-1.5">
                        <Button
                          size="xs"
                          variant="outline"
                          onClick={() => handleToggleActive(item)}
                        >
                          {item.is_active ? 'Disable' : 'Enable'}
                        </Button>
                        <Button
                          size="xs"
                          variant="ghost"
                          icon={Edit3}
                          onClick={() => openEditModal(item)}
                        >
                          Edit
                        </Button>
                        <Button
                          size="xs"
                          variant="ghost"
                          className="text-rose-600 hover:text-rose-700 hover:bg-rose-50"
                          icon={Trash2}
                          onClick={() => setDeleteTarget(item)}
                        >
                          Remove
                        </Button>
                      </div>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        )}
      </Card>

      {/* Create / Edit Tutorial Modal */}
      <Modal
        isOpen={isFormOpen}
        onClose={() => !isSubmitting && !isUploadingVideo && setIsFormOpen(false)}
        title={editingItem ? `Edit Video Tutorial` : 'Add Video Tutorial'}
        maxWidth="max-w-lg"
      >
        <form onSubmit={handleSaveTutorial} className="space-y-4">
          {formError && (
            <AlertBanner
              variant="error"
              title="Validation Error"
              message={formError}
              onClose={() => setFormError(null)}
            />
          )}

          <Input
            label="Tutorial Title"
            id="tutorial-title"
            value={formState.title}
            onChange={(e) => setFormState({ ...formState, title: e.target.value })}
            placeholder="e.g. How to Submit Google Play Orders"
            helperText="Displayed as the button label in the Telegram bot Help menu."
            required
            disabled={isSubmitting || isUploadingVideo}
          />

          {/* Local Video Upload from Device -> Automatic Telegram File ID */}
          <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3.5 space-y-2.5">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
              <div>
                <p className="text-xs font-semibold text-slate-800 flex items-center gap-1.5">
                  <FileVideo className="w-4 h-4 text-brand-600" />
                  Upload Video File from Device
                </p>
                <p className="text-[11px] text-slate-500 mt-0.5">
                  Select an MP4, MOV, WEBM, or MKV file (up to 50 MB) to automatically generate a Telegram File ID.
                </p>
              </div>
              <div className="flex items-center gap-1.5 shrink-0">
                <input
                  ref={fileInputRef}
                  id="tutorial-device-video-input"
                  type="file"
                  accept="video/*,.mp4,.mov,.webm,.mkv,.m4v,.avi"
                  onChange={handleDeviceFileSelected}
                  className="hidden"
                  disabled={isSubmitting || isUploadingVideo}
                />
                <Button
                  type="button"
                  size="xs"
                  variant="outline"
                  icon={Upload}
                  onClick={() => fileInputRef.current?.click()}
                  disabled={isSubmitting || isUploadingVideo}
                >
                  {isUploadingVideo ? 'Uploading...' : 'Upload from Device'}
                </Button>
              </div>
            </div>

            {isUploadingVideo && (
              <div className="space-y-1 pt-1">
                <div className="flex items-center justify-between text-[11px] text-brand-700 font-medium">
                  <span className="truncate max-w-xs">
                    Uploading {selectedVideoFile?.name || 'video'} to Telegram...
                  </span>
                  <span>{uploadProgress}%</span>
                </div>
                <div className="w-full h-1.5 bg-slate-200 rounded-full overflow-hidden">
                  <div
                    className="h-full bg-brand-600 transition-all duration-200"
                    style={{ width: `${uploadProgress}%` }}
                  />
                </div>
              </div>
            )}

            {uploadMeta && !isUploadingVideo && (
              <div className="flex items-start justify-between gap-2 rounded-md bg-emerald-50 border border-emerald-200 px-2.5 py-2 text-[11px] text-emerald-800">
                <div className="flex items-start gap-1.5 min-w-0">
                  <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600 shrink-0 mt-0.5" />
                  <div className="min-w-0">
                    <p className="font-semibold truncate">
                      Uploaded: {uploadMeta.filename} ({formatFileSize(uploadMeta.file_size)}
                      {uploadMeta.duration ? ` • ${uploadMeta.duration}s` : ''})
                    </p>
                    <p className="text-emerald-700">
                      Telegram File ID populated automatically below — ready to save!
                    </p>
                  </div>
                </div>
              </div>
            )}

            {uploadError && !isUploadingVideo && (
              <div className="rounded-md bg-rose-50 border border-rose-200 px-2.5 py-2 text-[11px] text-rose-800 flex items-start justify-between gap-2">
                <div className="flex items-start gap-1.5">
                  <AlertCircle className="w-3.5 h-3.5 text-rose-600 shrink-0 mt-0.5" />
                  <span>{uploadError}</span>
                </div>
                {selectedVideoFile && (
                  <button
                    type="button"
                    onClick={() => uploadLocalVideoFile(selectedVideoFile)}
                    className="font-semibold text-rose-700 hover:text-rose-900 underline shrink-0"
                  >
                    Retry
                  </button>
                )}
              </div>
            )}
          </div>

          <Input
            label="Telegram Video File ID (Auto-filled on Upload or Enter Manually)"
            id="tutorial-file-id"
            value={formState.file_id}
            onChange={(e) => setFormState({ ...formState, file_id: e.target.value })}
            placeholder="e.g. BAACAgIAAxkBAAI..."
            helperText="Delivers native streaming video directly inside Telegram chat with zero external redirect."
            disabled={isSubmitting || isUploadingVideo}
          />

          <Input
            label="Video URL (Optional Fallback — YouTube, Google Drive, Telegram Link, or Direct MP4)"
            id="tutorial-video-url"
            value={formState.video_url}
            onChange={(e) => setFormState({ ...formState, video_url: e.target.value })}
            placeholder="https://..."
            helperText="Optional external link if not uploading a local video file."
            disabled={isSubmitting || isUploadingVideo}
          />

          <div>
            <label htmlFor="tutorial-description" className="block text-xs font-medium text-slate-700 mb-1">
              Short Caption / Description (Optional)
            </label>
            <textarea
              id="tutorial-description"
              rows={3}
              value={formState.description}
              onChange={(e) => setFormState({ ...formState, description: e.target.value })}
              placeholder="Brief instructions shown alongside the video..."
              className="block w-full rounded-lg border border-slate-300 text-xs p-2.5 focus:outline-none focus:border-brand-500 focus:ring-1 focus:ring-brand-500 disabled:bg-slate-50"
              disabled={isSubmitting}
            />
          </div>

          <div className="grid grid-cols-2 gap-3 items-center">
            <Input
              label="Display Order"
              id="tutorial-display-order"
              type="number"
              min="0"
              value={formState.display_order}
              onChange={(e) => setFormState({ ...formState, display_order: e.target.value })}
              disabled={isSubmitting}
            />

            <label className="flex items-center gap-2 pt-5 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={formState.is_active}
                onChange={(e) => setFormState({ ...formState, is_active: e.target.checked })}
                className="rounded border-slate-300 text-brand-600 focus:ring-brand-500"
                disabled={isSubmitting}
              />
              <span className="text-xs font-medium text-slate-700">Active (visible in bot)</span>
            </label>
          </div>

          <div className="flex items-center justify-end gap-2 pt-3 border-t border-slate-100">
            <Button
              type="button"
              variant="ghost"
              onClick={() => setIsFormOpen(false)}
              disabled={isSubmitting || isUploadingVideo}
            >
              Cancel
            </Button>
            <Button type="submit" variant="primary" disabled={isSubmitting || isUploadingVideo}>
              {isUploadingVideo ? 'Waiting for Upload...' : isSubmitting ? 'Saving...' : editingItem ? 'Save Changes' : 'Create Tutorial'}
            </Button>
          </div>
        </form>
      </Modal>

      {/* Remove (Soft-Archive) Confirmation Modal */}
      <Modal
        isOpen={Boolean(deleteTarget)}
        onClose={() => !isSubmitting && setDeleteTarget(null)}
        title="Remove Video Tutorial"
        maxWidth="max-w-md"
      >
        {deleteTarget && (
          <div className="space-y-4">
            <p className="text-xs text-slate-600">
              Remove <strong>{deleteTarget.title}</strong> from the Telegram bot&apos;s Help &amp; Video Tutorial menu?
              The record will be safely archived (never permanently deleted).
            </p>
            <div className="flex items-center justify-end gap-2 pt-3 border-t border-slate-100">
              <Button
                type="button"
                variant="ghost"
                onClick={() => setDeleteTarget(null)}
                disabled={isSubmitting}
              >
                Cancel
              </Button>
              <Button
                type="button"
                variant="danger"
                onClick={handleConfirmDelete}
                disabled={isSubmitting}
              >
                {isSubmitting ? 'Removing...' : 'Remove Tutorial'}
              </Button>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}
