"use client";

import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { admin, submissions, type SubmissionCreate, type User } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { AbstractForm } from "@/components/submission/abstract-form";
import { uploadAbstractDocument } from "@/components/submission/attachments-card";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { toast } from "@/hooks/use-toast";
import { ArrowLeft, Search, UserCheck } from "lucide-react";

const MAX_MATCHES = 8;

/** Admin-only: create a draft submission on behalf of another user. */
export default function AdminNewAbstractPage() {
  const router = useRouter();
  const { user } = useAuth();
  const [users, setUsers] = useState<User[]>([]);
  const [tracks, setTracks] = useState<string[]>([]);
  const [query, setQuery] = useState("");
  const [author, setAuthor] = useState<User | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    admin.getUsers().then(setUsers).catch((err: unknown) => {
      const msg = err instanceof Error ? err.message : "Failed to load users";
      toast({ title: "Error", description: msg, variant: "destructive" });
    });
    admin.getSettings().then((s) => setTracks(s.tracks ?? [])).catch(() => {});
  }, []);

  const matches = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return [];
    return users
      .filter(
        (u) =>
          u.full_name?.toLowerCase().includes(q) ||
          u.username?.toLowerCase().includes(q) ||
          u.email?.toLowerCase().includes(q),
      )
      .slice(0, MAX_MATCHES);
  }, [users, query]);

  if (user && user.role !== "admin") {
    return <p className="text-sm text-slate-500">Only admins can create submissions on behalf of other users.</p>;
  }

  const handleSubmit = async (data: SubmissionCreate, document?: File) => {
    if (!author) {
      toast({ title: "Choose a presenting author", description: "Select who this submission is for.", variant: "destructive" });
      window.scrollTo({ top: 0, behavior: "smooth" });
      return;
    }
    setSaving(true);
    try {
      const created = await submissions.create({ ...data, presenting_author_id: author.id });
      if (document) {
        try {
          await uploadAbstractDocument(created.id, document);
        } catch (err: unknown) {
          const msg = err instanceof Error ? err.message : "Upload failed";
          toast({
            title: "Draft saved, but the document upload failed",
            description: `${msg}. Attach it again on the abstract page before submitting.`,
            variant: "destructive",
          });
          router.push(`/admin/abstracts/${created.id}`);
          return;
        }
      }
      toast({
        title: "Draft saved",
        description: `Created for ${author.full_name}. Click Submit for Review on the next screen to send it to the committee.`,
      });
      router.push(`/admin/abstracts/${created.id}`);
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : "Failed to create abstract";
      toast({ title: "Error", description: msg, variant: "destructive" });
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <Button variant="ghost" size="sm" asChild className="mb-4 -ml-2">
        <Link href="/admin/abstracts">
          <ArrowLeft className="h-4 w-4" />
          Back to abstracts
        </Link>
      </Button>
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-slate-900">New Submission on Behalf of a User</h1>
        <p className="text-sm text-slate-500 mt-1">
          The selected user becomes the presenting author and will see this submission in their account.
          It is saved as a draft; submit it for review from the abstract page.
        </p>
      </div>

      <Card className="mb-6">
        <CardHeader>
          <CardTitle>Presenting author</CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          {author ? (
            <div className="flex items-center justify-between gap-3 rounded-md border border-indigo-200 bg-indigo-50 px-3 py-2">
              <div className="flex items-center gap-2 text-sm">
                <UserCheck className="h-4 w-4 text-indigo-600" />
                <span className="font-medium text-slate-900">{author.full_name}</span>
                <span className="text-slate-500 font-mono text-xs">@{author.username}</span>
                <span className="text-slate-500">{author.email}</span>
              </div>
              <Button variant="ghost" size="sm" onClick={() => setAuthor(null)}>
                Change
              </Button>
            </div>
          ) : (
            <>
              <div className="relative max-w-md">
                <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
                <Input
                  placeholder="Search by name, username, or email..."
                  className="pl-9"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  autoFocus
                />
              </div>
              {query.trim() && (
                <div className="rounded-md border border-slate-200 divide-y divide-slate-100 max-w-md">
                  {matches.length === 0 ? (
                    <p className="px-3 py-2 text-sm text-slate-500">
                      No matching users. The person must have an account first (Users page).
                    </p>
                  ) : (
                    matches.map((u) => (
                      <button
                        key={u.id}
                        type="button"
                        onClick={() => {
                          setAuthor(u);
                          setQuery("");
                        }}
                        className="w-full text-left px-3 py-2 text-sm hover:bg-slate-50"
                      >
                        <span className="font-medium text-slate-900">{u.full_name}</span>{" "}
                        <span className="text-slate-400 font-mono text-xs">@{u.username}</span>
                        <div className="text-xs text-slate-500">{u.email}</div>
                      </button>
                    ))
                  )}
                </div>
              )}
            </>
          )}
        </CardContent>
      </Card>

      <AbstractForm onSubmit={handleSubmit} submitLabel="Save Draft" loading={saving} tracks={tracks} requireDocument />
    </div>
  );
}
