package contracts

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func fixtureDir(parts ...string) string {
	args := []string{"..", "..", "..", "contracts", "workers", "v1", "fixtures"}
	args = append(args, parts...)
	return filepath.Join(args...)
}

type decodeFunc func([]byte) (any, error)

func decoderFor(kind string) decodeFunc {
	switch kind {
	case "job":
		return func(data []byte) (any, error) {
			value, err := DecodeJob(data)
			return value, err
		}
	case "result":
		return func(data []byte) (any, error) {
			value, err := DecodeResult(data)
			return value, err
		}
	case "heartbeat":
		return func(data []byte) (any, error) {
			value, err := DecodeHeartbeat(data)
			return value, err
		}
	case "cancellation":
		return func(data []byte) (any, error) {
			value, err := DecodeCancellation(data)
			return value, err
		}
	default:
		return nil
	}
}

func kindFromFilename(name string) string {
	if idx := strings.IndexByte(name, '.'); idx >= 0 {
		return name[:idx]
	}
	return name
}

func TestValidFixtures(t *testing.T) {
	files, err := filepath.Glob(filepath.Join(fixtureDir("valid"), "*.json"))
	if err != nil {
		t.Fatalf("erro ao listar fixtures válidas: %v", err)
	}
	if len(files) == 0 {
		t.Fatal("nenhuma fixture válida encontrada")
	}

	seen := map[string]int{}
	for _, path := range files {
		name := filepath.Base(path)
		kind := kindFromFilename(name)
		decoder := decoderFor(kind)
		if decoder == nil {
			t.Fatalf("fixture com tipo desconhecido: %s", name)
		}

		data, err := os.ReadFile(path)
		if err != nil {
			t.Fatalf("erro ao ler %s: %v", name, err)
		}
		value, err := decoder(data)
		if err != nil {
			t.Errorf("%s deveria ser válida: %v", name, err)
			continue
		}
		seen[kind]++

		// Round-trip JSON deve continuar válido.
		encoded, err := json.Marshal(value)
		if err != nil {
			t.Errorf("%s: falha ao serializar: %v", name, err)
			continue
		}
		if _, err := decoder(encoded); err != nil {
			t.Errorf("%s: round-trip inválido: %v\njson: %s", name, err, encoded)
		}
	}

	for _, kind := range []string{"job", "result", "heartbeat", "cancellation"} {
		if seen[kind] == 0 {
			t.Errorf("nenhuma fixture válida para %q", kind)
		}
	}
}

func TestInvalidFixtures(t *testing.T) {
	files, err := filepath.Glob(filepath.Join(fixtureDir("invalid"), "*.json"))
	if err != nil {
		t.Fatalf("erro ao listar fixtures inválidas: %v", err)
	}
	if len(files) == 0 {
		t.Fatal("nenhuma fixture inválida encontrada")
	}

	for _, path := range files {
		name := filepath.Base(path)
		kind := kindFromFilename(name)
		decoder := decoderFor(kind)
		if decoder == nil {
			t.Fatalf("fixture com tipo desconhecido: %s", name)
		}

		data, err := os.ReadFile(path)
		if err != nil {
			t.Fatalf("erro ao ler %s: %v", name, err)
		}
		if _, err := decoder(data); err == nil {
			t.Errorf("%s deveria ser rejeitada", name)
		}
	}
}

func TestDecodeStrictRejectsTrailingData(t *testing.T) {
	valid := `{"schema_version":"v1","job_id":"j1","type":"rag.ingest","attempt":1,"timeout_seconds":1,"created_at":"2026-12-18T12:00:00Z","idempotency_key":"k","payload":{}}`
	if _, err := DecodeJob([]byte(valid)); err != nil {
		t.Fatalf("payload base deveria ser válido: %v", err)
	}
	if _, err := DecodeJob([]byte(valid + " {}")); err == nil {
		t.Fatal("dados extras deveriam ser rejeitados")
	}
}

func TestResultRejectsFinishedBeforeStarted(t *testing.T) {
	output := map[string]any{"ok": true}
	result := Result{
		SchemaVersion: SchemaVersion,
		JobID:         "j1",
		Status:        "succeeded",
		Attempt:       1,
		StartedAt:     "2026-12-18T12:00:05Z",
		FinishedAt:    "2026-12-18T12:00:01Z",
		DurationMS:    10,
		Output:        &output,
	}
	if err := result.Validate(); err == nil {
		t.Fatal("finished_at anterior a started_at deveria falhar")
	}
}

func TestResultEmptyOutputRoundTrip(t *testing.T) {
	output := map[string]any{}
	result := Result{
		SchemaVersion: SchemaVersion,
		JobID:         "j1",
		Status:        "succeeded",
		Attempt:       1,
		StartedAt:     "2026-12-18T12:00:00Z",
		FinishedAt:    "2026-12-18T12:00:01Z",
		DurationMS:    1000,
		Output:        &output,
	}
	encoded, err := json.Marshal(result)
	if err != nil {
		t.Fatalf("falha ao serializar: %v", err)
	}
	if !strings.Contains(string(encoded), `"output":{}`) {
		t.Fatalf("output vazio deveria ser preservado: %s", encoded)
	}
	if _, err := DecodeResult(encoded); err != nil {
		t.Fatalf("round-trip com output vazio falhou: %v", err)
	}
}

func TestJobEffectivePriority(t *testing.T) {
	job := Job{}
	if got := job.EffectivePriority(); got != 50 {
		t.Fatalf("default de prioridade deveria ser 50, veio %d", got)
	}
	priority := 10
	job.Priority = &priority
	if got := job.EffectivePriority(); got != 10 {
		t.Fatalf("prioridade explícita deveria ser 10, veio %d", got)
	}
}
