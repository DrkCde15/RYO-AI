// Package contracts define os contratos workers/v1 compartilhados entre o
// backend Python e workers escritos em Go.
//
// Não há serviço Go neste módulo: apenas tipos, decodificação estrita
// (campos desconhecidos e obrigatórios) e validação equivalentes aos JSON
// Schemas em contracts/workers/v1/*.schema.json.
package contracts

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"regexp"
	"time"
	"unicode/utf8"
)

// SchemaVersion é a versão atual dos contratos de workers.
const SchemaVersion = "v1"

var (
	jobTypePattern             = regexp.MustCompile(`^[a-z][a-z0-9_.-]*$`)
	traceparentPattern         = regexp.MustCompile(`^[0-9a-f]{2}-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$`)
	jobRequiredFields          = []string{"schema_version", "job_id", "type", "attempt", "timeout_seconds", "created_at", "idempotency_key", "payload"}
	resultRequiredFields       = []string{"schema_version", "job_id", "status", "attempt", "started_at", "finished_at", "duration_ms"}
	heartbeatRequiredFields    = []string{"schema_version", "worker_id", "sent_at", "status", "active_jobs"}
	cancellationRequiredFields = []string{"schema_version", "job_id", "requested_at", "reason"}
)

// Job é a tarefa entregue a um worker.
type Job struct {
	SchemaVersion  string            `json:"schema_version"`
	JobID          string            `json:"job_id"`
	Type           string            `json:"type"`
	Attempt        int               `json:"attempt"`
	TimeoutSeconds float64           `json:"timeout_seconds"`
	CreatedAt      string            `json:"created_at"`
	IdempotencyKey string            `json:"idempotency_key"`
	Payload        map[string]any    `json:"payload"`
	Priority       *int              `json:"priority,omitempty"`
	Traceparent    *string           `json:"traceparent,omitempty"`
	Metadata       map[string]string `json:"metadata,omitempty"`
}

// EffectivePriority devolve a prioridade informada ou o default 50.
func (j Job) EffectivePriority() int {
	if j.Priority == nil {
		return 50
	}
	return *j.Priority
}

// Validate verifica as regras de job.schema.json.
func (j Job) Validate() error {
	if err := checkVersion(j.SchemaVersion); err != nil {
		return err
	}
	if err := checkString("job_id", j.JobID, 1, 128); err != nil {
		return err
	}
	if err := checkString("type", j.Type, 1, 128); err != nil {
		return err
	}
	if !jobTypePattern.MatchString(j.Type) {
		return fmt.Errorf("type: padrão inválido %q", j.Type)
	}
	if j.Attempt < 1 || j.Attempt > 1000 {
		return fmt.Errorf("attempt deve estar entre 1 e 1000")
	}
	if !isFinite(j.TimeoutSeconds) || j.TimeoutSeconds <= 0 || j.TimeoutSeconds > 86400 {
		return fmt.Errorf("timeout_seconds deve estar em (0, 86400]")
	}
	if _, err := parseTimestamp("created_at", j.CreatedAt); err != nil {
		return err
	}
	if err := checkString("idempotency_key", j.IdempotencyKey, 1, 256); err != nil {
		return err
	}
	if j.Payload == nil {
		return fmt.Errorf("payload deve ser um objeto JSON")
	}
	if j.Priority != nil && (*j.Priority < 0 || *j.Priority > 100) {
		return fmt.Errorf("priority deve estar entre 0 e 100")
	}
	if j.Traceparent != nil && !traceparentPattern.MatchString(*j.Traceparent) {
		return fmt.Errorf("traceparent inválido")
	}
	return nil
}

// ResultError descreve a falha de um job.
type ResultError struct {
	Code    string         `json:"code"`
	Message string         `json:"message"`
	Details map[string]any `json:"details,omitempty"`
}

// Validate verifica as regras do objeto error de result.schema.json.
func (e ResultError) Validate() error {
	if err := checkString("error.code", e.Code, 1, 128); err != nil {
		return err
	}
	return checkString("error.message", e.Message, 1, 2000)
}

// Result é o resultado final de uma tentativa de job.
type Result struct {
	SchemaVersion string          `json:"schema_version"`
	JobID         string          `json:"job_id"`
	Status        string          `json:"status"`
	Attempt       int             `json:"attempt"`
	StartedAt     string          `json:"started_at"`
	FinishedAt    string          `json:"finished_at"`
	DurationMS    float64         `json:"duration_ms"`
	Output        *map[string]any `json:"output,omitempty"`
	Error         *ResultError    `json:"error,omitempty"`
	Retryable     bool            `json:"retryable,omitempty"`
	WorkerID      *string         `json:"worker_id,omitempty"`
}

// Validate verifica as regras de result.schema.json (incluindo semântica de
// timestamps e presença de output/error por status).
func (r Result) Validate() error {
	if err := checkVersion(r.SchemaVersion); err != nil {
		return err
	}
	if err := checkString("job_id", r.JobID, 1, 128); err != nil {
		return err
	}
	switch r.Status {
	case "succeeded":
		if r.Output == nil {
			return fmt.Errorf("output é obrigatório quando status=succeeded")
		}
	case "failed":
		if r.Error == nil {
			return fmt.Errorf("error é obrigatório quando status=failed")
		}
	case "cancelled":
	default:
		return fmt.Errorf("status inválido: %q", r.Status)
	}
	if r.Attempt < 1 || r.Attempt > 1000 {
		return fmt.Errorf("attempt deve estar entre 1 e 1000")
	}
	started, err := parseTimestamp("started_at", r.StartedAt)
	if err != nil {
		return err
	}
	finished, err := parseTimestamp("finished_at", r.FinishedAt)
	if err != nil {
		return err
	}
	if finished.Before(started) {
		return fmt.Errorf("finished_at não pode ser anterior a started_at")
	}
	if !isFinite(r.DurationMS) || r.DurationMS < 0 {
		return fmt.Errorf("duration_ms deve ser um número >= 0")
	}
	if r.Error != nil {
		if err := r.Error.Validate(); err != nil {
			return err
		}
	}
	if r.WorkerID != nil {
		if err := checkString("worker_id", *r.WorkerID, 1, 128); err != nil {
			return err
		}
	}
	return nil
}

// Heartbeat sinaliza vida e capacidade do worker.
type Heartbeat struct {
	SchemaVersion string   `json:"schema_version"`
	WorkerID      string   `json:"worker_id"`
	SentAt        string   `json:"sent_at"`
	Status        string   `json:"status"`
	ActiveJobs    int      `json:"active_jobs"`
	CurrentJobIDs []string `json:"current_job_ids,omitempty"`
}

// Validate verifica as regras de heartbeat.schema.json.
func (h Heartbeat) Validate() error {
	if err := checkVersion(h.SchemaVersion); err != nil {
		return err
	}
	if err := checkString("worker_id", h.WorkerID, 1, 128); err != nil {
		return err
	}
	if _, err := parseTimestamp("sent_at", h.SentAt); err != nil {
		return err
	}
	if h.ActiveJobs < 0 || h.ActiveJobs > 1000 {
		return fmt.Errorf("active_jobs deve estar entre 0 e 1000")
	}
	switch h.Status {
	case "idle":
		if h.ActiveJobs != 0 {
			return fmt.Errorf("status=idle exige active_jobs=0")
		}
		if len(h.CurrentJobIDs) != 0 {
			return fmt.Errorf("status=idle não pode ter current_job_ids")
		}
	case "busy":
		if h.ActiveJobs < 1 {
			return fmt.Errorf("status=busy exige active_jobs>=1")
		}
	case "draining":
	default:
		return fmt.Errorf("status inválido: %q", h.Status)
	}
	if len(h.CurrentJobIDs) > 1000 {
		return fmt.Errorf("current_job_ids excede 1000 itens")
	}
	seen := make(map[string]struct{}, len(h.CurrentJobIDs))
	for _, id := range h.CurrentJobIDs {
		if err := checkString("current_job_ids", id, 1, 128); err != nil {
			return err
		}
		if _, duplicate := seen[id]; duplicate {
			return fmt.Errorf("current_job_ids contém duplicado: %q", id)
		}
		seen[id] = struct{}{}
	}
	return nil
}

// Cancellation pede cancelamento cooperativo de um job.
type Cancellation struct {
	SchemaVersion      string   `json:"schema_version"`
	JobID              string   `json:"job_id"`
	RequestedAt        string   `json:"requested_at"`
	Reason             string   `json:"reason"`
	RequestedBy        *string  `json:"requested_by,omitempty"`
	GracePeriodSeconds *float64 `json:"grace_period_seconds,omitempty"`
	Note               string   `json:"note,omitempty"`
}

// Validate verifica as regras de cancellation.schema.json.
func (c Cancellation) Validate() error {
	if err := checkVersion(c.SchemaVersion); err != nil {
		return err
	}
	if err := checkString("job_id", c.JobID, 1, 128); err != nil {
		return err
	}
	if _, err := parseTimestamp("requested_at", c.RequestedAt); err != nil {
		return err
	}
	if err := checkString("reason", c.Reason, 1, 500); err != nil {
		return err
	}
	if c.RequestedBy != nil {
		if err := checkString("requested_by", *c.RequestedBy, 1, 128); err != nil {
			return err
		}
	}
	if c.GracePeriodSeconds != nil {
		v := *c.GracePeriodSeconds
		if !isFinite(v) || v < 0 || v > 300 {
			return fmt.Errorf("grace_period_seconds deve estar entre 0 e 300")
		}
	}
	return checkString("note", c.Note, 0, 1000)
}

// DecodeJob decodifica e valida um Job estrito (sem campos extras).
func DecodeJob(data []byte) (Job, error) {
	var job Job
	if err := decodeStrict(data, &job, jobRequiredFields); err != nil {
		return Job{}, err
	}
	if err := job.Validate(); err != nil {
		return Job{}, err
	}
	return job, nil
}

// DecodeResult decodifica e valida um Result estrito.
func DecodeResult(data []byte) (Result, error) {
	var result Result
	if err := decodeStrict(data, &result, resultRequiredFields); err != nil {
		return Result{}, err
	}
	if err := result.Validate(); err != nil {
		return Result{}, err
	}
	return result, nil
}

// DecodeHeartbeat decodifica e valida um Heartbeat estrito.
func DecodeHeartbeat(data []byte) (Heartbeat, error) {
	var heartbeat Heartbeat
	if err := decodeStrict(data, &heartbeat, heartbeatRequiredFields); err != nil {
		return Heartbeat{}, err
	}
	if err := heartbeat.Validate(); err != nil {
		return Heartbeat{}, err
	}
	return heartbeat, nil
}

// DecodeCancellation decodifica e valida uma Cancellation estrita.
func DecodeCancellation(data []byte) (Cancellation, error) {
	var cancellation Cancellation
	if err := decodeStrict(data, &cancellation, cancellationRequiredFields); err != nil {
		return Cancellation{}, err
	}
	if err := cancellation.Validate(); err != nil {
		return Cancellation{}, err
	}
	return cancellation, nil
}

func decodeStrict(data []byte, dst any, required []string) error {
	var raw map[string]json.RawMessage
	if err := json.Unmarshal(data, &raw); err != nil {
		return fmt.Errorf("JSON inválido: %w", err)
	}
	for _, field := range required {
		if _, ok := raw[field]; !ok {
			return fmt.Errorf("campo obrigatório ausente: %s", field)
		}
	}

	dec := json.NewDecoder(bytes.NewReader(data))
	dec.DisallowUnknownFields()
	if err := dec.Decode(dst); err != nil {
		return fmt.Errorf("contrato inválido: %w", err)
	}
	if err := dec.Decode(&struct{}{}); !errors.Is(err, io.EOF) {
		if err == nil {
			return errors.New("dados extras após o JSON")
		}
		return fmt.Errorf("dados extras após o JSON: %w", err)
	}
	return nil
}

func checkVersion(value string) error {
	if value != SchemaVersion {
		return fmt.Errorf("schema_version deve ser %q", SchemaVersion)
	}
	return nil
}

func checkString(field, value string, minLen, maxLen int) error {
	n := utf8.RuneCountInString(value)
	if n < minLen {
		return fmt.Errorf("%s: tamanho mínimo %d", field, minLen)
	}
	if maxLen >= 0 && n > maxLen {
		return fmt.Errorf("%s: tamanho máximo %d", field, maxLen)
	}
	return nil
}

func parseTimestamp(field, value string) (time.Time, error) {
	parsed, err := time.Parse(time.RFC3339, value)
	if err != nil {
		return time.Time{}, fmt.Errorf("%s: date-time RFC3339 inválido: %q", field, value)
	}
	return parsed, nil
}

func isFinite(value float64) bool {
	return !math.IsNaN(value) && !math.IsInf(value, 0)
}
