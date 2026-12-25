export interface User {
  id: string;
  email: string;
  name: string;
  is_admin: boolean;
  disabled: boolean;
  used_bytes: number;
  max_upload_bytes: number | null;
  created_at: string;
}

export interface FileItem {
  id: string;
  name: string;
  mime: string;
  size: number;
  status: string;
  folder_id: string | null;
  starred: boolean;
  sha256: string | null;
  parts: number;
  thumb: boolean;
  created_at: string;
  updated_at: string;
}

export interface FileList {
  items: FileItem[];
  total: number;
  page: number;
  page_size: number;
}

export interface Folder {
  id: string;
  name: string;
  parent_id: string | null;
  created_at: string;
}

export interface Share {
  id: string;
  file_id: string;
  file_name: string;
  token: string;
  expires_at: string | null;
  has_password: boolean;
  max_downloads: number | null;
  downloads: number;
  revoked: boolean;
  created_at: string;
}

export interface PublicShare {
  name: string;
  mime: string;
  size: number;
  expires_at: string | null;
  has_password: boolean;
  downloads: number;
}

export interface Usage {
  used_bytes: number;
  file_count: number;
  trash_count: number;
  share_count: number;
}

export interface AdminStats {
  users: number;
  files: number;
  stored_bytes: number;
  shares: number;
  storage_mode: string;
}
