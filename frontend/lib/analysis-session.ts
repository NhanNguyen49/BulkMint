export type AnalysisRequest = {
  file: File;
  revision: number;
};

export type AnalysisSnapshot<Result> = AnalysisRequest & { result: Result };

export class AnalysisSession<Result> {
  private file: File | null = null;
  private revision = 0;
  private snapshot: AnalysisSnapshot<Result> | null = null;

  select(file: File | null) {
    this.file = file;
    this.revision += 1;
    this.snapshot = null;
  }

  begin(): AnalysisRequest | null {
    if (!this.file) return null;
    this.revision += 1;
    this.snapshot = null;
    return { file: this.file, revision: this.revision };
  }

  isCurrent(request: AnalysisRequest): boolean {
    return request.file === this.file && request.revision === this.revision;
  }

  complete(request: AnalysisRequest, result: Result): boolean {
    if (!this.isCurrent(request)) return false;
    this.snapshot = { ...request, result };
    return true;
  }

  forSave(): AnalysisSnapshot<Result> | null {
    return this.snapshot && this.isCurrent(this.snapshot) ? this.snapshot : null;
  }
}
