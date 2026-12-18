"use client";

import { useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import Link from "next/link";
import { admin, submissions, type Submission, type SubmissionCreate } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { AbstractForm } from "@/components/submission/abstract-form";
import { Button } from "@/components/ui/button";
import { toast } from "@/hooks/use-toast";
import { ArrowLeft } from "lucide-react";

export default function AdminEditAbstractPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { user } = useAuth();
  const [submission, setSubmission] = useState<Submission | null>(null);
  const [tracks, setTracks] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    admin.getSettings().then((s) => setTracks(s.tracks ?? [])).catch(() => {});
  }, []);

  useEffect(() => {
    if (!id) return;
    submissions
      .get(id)
      .then(setSubmission)
      .catch((err: unknown) => {
        const msg = err instanceof Error ? err.message : "Failed to load abstract";
        toast({ title: "Error", description: msg, variant: "destructive" });
      })
      .finally(() => setLoading(false));
  }, [id]);

  const handleSubmit = async (data: SubmissionCreate) => {
    if (!id) return;
    setSaving(true);
    try {
      await submissions.update(id, data);
      toast({ title: "Saved", description: "Abstract updated successfully." });
      router.push(`/admin/abstracts/${id}`);
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : "Failed to save";
      toast({ title: "Error", description: msg, variant: "destructive" });
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return (
      <div className="space-y-4">
        <div className="h-8 w-64 rounded bg-slate-200 animate-pulse" />
        <div className="h-96 rounded-lg bg-slate-200 animate-pulse" />
      </div>
    );
  }

  if (!submission) return null;

  return (
    <div>
      <Button variant="ghost" size="sm" asChild className="mb-4 -ml-2">
        <Link href={`/admin/abstracts/${id}`}>
          <ArrowLeft className="h-4 w-4" />
          Back to abstract
        </Link>
      </Button>
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-slate-900">Edit Abstract</h1>
        <p className="text-sm text-slate-500 mt-1">{submission.title}</p>
      </div>
      {user && submission.presenting_author_id !== user.id && (
        <div className="mb-6 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          You are editing on behalf of{" "}
          <strong>{submission.presenting_author.full_name}</strong> ({submission.presenting_author.email}).
          Changes are recorded in the audit log.
        </div>
      )}
      <AbstractForm
        defaultValues={{
          title: submission.title,
          abstract_text: submission.abstract_text,
          co_authors: submission.co_authors,
          keywords: submission.keywords,
          track: submission.track,
          submission_type_preference: submission.submission_type_preference,
        }}
        onSubmit={handleSubmit}
        submitLabel="Save Changes"
        loading={saving}
        tracks={tracks}
      />
    </div>
  );
}
