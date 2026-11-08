export type CropSelection = {
  parentFile: File;
  cropFile: File;
  cropIndex: number;
  revision: number;
};

export type CropAnalysisSnapshot<Result> = CropSelection & { result: Result };

export type CropSaveRequest<Result> = CropAnalysisSnapshot<Result> & {
  saveRevision: number;
};

export class BulkCropSession<Result> {
  private parentFile: File | null = null;
  private cropFile: File | null = null;
  private cropIndex: number | null = null;
  private revision = 0;
  private saveRevision = 0;
  private snapshot: CropAnalysisSnapshot<Result> | null = null;
  private saving = false;
  private saved = false;

  selectParent(parentFile: File | null) {
    this.parentFile = parentFile;
    this.invalidateCrop();
  }

  selectCrop(parentFile: File, cropIndex: number, cropFile: File): boolean {
    if (parentFile !== this.parentFile) return false;
    this.cropFile = cropFile;
    this.cropIndex = cropIndex;
    this.revision += 1;
    this.snapshot = null;
    this.saving = false;
    this.saved = false;
    return true;
  }

  beginAnalysis(): CropSelection | null {
    if (!this.parentFile || !this.cropFile || this.cropIndex === null) return null;
    this.revision += 1;
    this.snapshot = null;
    this.saving = false;
    this.saved = false;
    return {
      parentFile: this.parentFile,
      cropFile: this.cropFile,
      cropIndex: this.cropIndex,
      revision: this.revision,
    };
  }

  isCurrent(request: CropSelection): boolean {
    return (
      request.parentFile === this.parentFile &&
      request.cropFile === this.cropFile &&
      request.cropIndex === this.cropIndex &&
      request.revision === this.revision
    );
  }

  completeAnalysis(request: CropSelection, result: Result): boolean {
    if (!this.isCurrent(request)) return false;
    this.snapshot = { ...request, result };
    return true;
  }

  beginSave(result: Result): CropSaveRequest<Result> | null {
    if (!this.snapshot || !this.isCurrent(this.snapshot) || this.saving || this.saved) {
      return null;
    }
    this.saving = true;
    this.saveRevision += 1;
    return { ...this.snapshot, result, saveRevision: this.saveRevision };
  }

  completeSave(request: CropSaveRequest<Result>): boolean {
    if (!this.isCurrent(request) || request.saveRevision !== this.saveRevision) return false;
    this.saving = false;
    this.saved = true;
    return true;
  }

  failSave(request: CropSaveRequest<Result>): boolean {
    if (!this.isCurrent(request) || request.saveRevision !== this.saveRevision) return false;
    this.saving = false;
    return true;
  }

  private invalidateCrop() {
    this.cropFile = null;
    this.cropIndex = null;
    this.revision += 1;
    this.snapshot = null;
    this.saving = false;
    this.saved = false;
  }
}
