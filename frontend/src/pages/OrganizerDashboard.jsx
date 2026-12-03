import { useEffect, useMemo, useState } from 'react';
import { useLocation, useNavigate, useParams } from 'react-router-dom';
import { AlertTriangle, CalendarDays, RefreshCw } from 'lucide-react';
import { Button } from '../components/UI';
import apiClient from '../api/client';
import {
  fetchJudgeApplications,
  fetchTournament,
  getSpreadsheetError,
} from '../api/spreadsheet';

const RATING_LABELS = {
  hiring: 'Нанимающийся',
  negotiating: 'Отправляющий на переговоры',
  trusting: 'Доверяющий собственность',
};

function getPhaseGroup(slot) {
  const phase = slot.phase || '';
  if (/групп|^группа/i.test(phase)) return 'Групповой этап';
  if (/финал|место|1\/\d+/i.test(phase)) return 'Плей-офф';
  if (Number(slot.match_count) === 0) return 'Перерывы и резервы';
  return phase || 'Этап не указан';
}

function formatMatchCount(count) {
  const plural = new Intl.PluralRules('ru').select(Number(count));
  const word = {
    one: 'матч',
    few: 'матча',
    many: 'матчей',
    other: 'матча',
  }[plural];
  return `${count} ${word}`;
}

export default function OrganizerDashboard() {
  const navigate = useNavigate();
  const location = useLocation();
  const { competitionId } = useParams();
  const [sourceState, setSourceState] = useState({
    tournamentId: null,
    tournament: null,
    error: '',
  });
  const loadingTournament = sourceState.tournamentId !== competitionId;
  const tournament = loadingTournament ? null : sourceState.tournament;
  const tournamentError = loadingTournament ? '' : sourceState.error;
  const [scenarios, setScenarios] = useState({});
  const initialScenario = useMemo(() => ({
    selectedSlotId: location.state?.selectedSlotId || location.state?.selectedSlot?.id || '',
    aiResult: location.state?.aiResult || null,
    allocation: location.state?.allocation || null,
    assignmentOverrides: location.state?.assignmentOverrides || {},
  }), [location.state]);
  const scenario = scenarios[competitionId] || initialScenario;
  const { selectedSlotId, aiResult, allocation, assignmentOverrides } = scenario;
  const [loadingAnalysis, setLoadingAnalysis] = useState(false);
  const [analysisErrorState, setAnalysisErrorState] = useState({
    tournamentId: null,
    error: '',
  });
  const aiError = analysisErrorState.tournamentId === competitionId
    ? analysisErrorState.error
    : '';
  const invitationRecommendations = aiResult?.invitation_recommendations
    || allocation?.invitation_recommendations;
  const invitationMessage = invitationRecommendations?.needed_count
    ? `Здравствуйте! Приглашаем вас рассмотреть участие судьёй на турнире «${tournament?.title || 'турнир'}»${tournament?.dates?.length ? ` (${tournament.dates.join(', ')})` : ''}. Пожалуйста, подтвердите доступность и сообщите о возможном конфликте интересов.`
    : '';
  const [applicationState, setApplicationState] = useState({
    tournamentId: null,
    applications: [],
    error: '',
  });
  const applications = applicationState.tournamentId === competitionId
    ? applicationState.applications
    : [];
  const applicationsError = applicationState.tournamentId === competitionId
    ? applicationState.error
    : '';
  const applicationsLoading = applicationState.tournamentId !== competitionId;
  const [showAllCandidates, setShowAllCandidates] = useState(false);
  const [isSaving, setIsSaving] = useState(false);

  const updateScenario = updates => {
    setScenarios(current => {
      const currentScenario = current[competitionId] || initialScenario;
      const nextUpdates = typeof updates === 'function'
        ? updates(currentScenario)
        : updates;
      return {
        ...current,
        [competitionId]: { ...currentScenario, ...nextUpdates },
      };
    });
  };

  useEffect(() => {
    let active = true;
    fetchTournament(competitionId)
      .then(data => {
        if (active) {
          setSourceState({
            tournamentId: competitionId,
            tournament: data,
            error: '',
          });
        }
      })
      .catch(error => {
        if (active) {
          setSourceState({
            tournamentId: competitionId,
            tournament: null,
            error: getSpreadsheetError(error),
          });
        }
      });
    fetchJudgeApplications(competitionId)
      .then(items => {
        if (active) {
          setApplicationState({
            tournamentId: competitionId,
            applications: items,
            error: '',
          });
        }
      })
      .catch(error => {
        if (active) {
          setApplicationState({
            tournamentId: competitionId,
            applications: [],
            error: getSpreadsheetError(error),
          });
        }
      });
    apiClient.get(
      `/allocation/${encodeURIComponent(competitionId)}/decisions`,
    )
      .then(({ data }) => {
        if (active && data.decision) {
          setScenarios(current => ({
            ...current,
            [competitionId]: {
              ...(current[competitionId] || initialScenario),
              assignmentOverrides: data.decision.assignments || {},
              allocation: data.decision.allocation || null,
            },
          }));
        }
      })
      .catch(error => {
        if (active) {
          setAnalysisErrorState({
            tournamentId: competitionId,
            error: getSpreadsheetError(error),
          });
        }
      });

    return () => { active = false; };
  }, [competitionId, initialScenario]);

  const schedule = (tournament?.schedule || []).map(slot => {
    const proposal = allocation?.slots.find(item => item.slot_id === slot.id);
    const proposedJudgeIds = proposal
      ? [
          ...Object.values(proposal.panels).flatMap(panel => panel.judge_ids),
          ...(proposal.reserve.judge_id ? [proposal.reserve.judge_id] : []),
        ]
      : slot.judge_ids || [];
    const judgeIds = assignmentOverrides[slot.id] || proposedJudgeIds;
    return {
      ...slot,
      judge_ids: judgeIds,
      assigned_judge_count: judgeIds.length,
    };
  });
  const firstProblemSlotId = allocation?.slots.find(
    slot => slot.status === 'needs_review',
  )?.slot_id;
  const activeSlotId = schedule.some(slot => slot.id === selectedSlotId)
    ? selectedSlotId
    : firstProblemSlotId
    || schedule.find(slot => slot.match_count > 0)?.id
    || schedule[0]?.id
    || '';
  const selectedSlot = schedule.find(slot => slot.id === activeSlotId) || null;
  const unassignedSlotCount = schedule.filter(
    slot => slot.assigned_judge_count === 0 && slot.match_count > 0,
  ).length;
  const assignedJudgeIds = new Set(schedule.flatMap(slot => slot.judge_ids.map(String)));
  const assignedJudgeCount = assignedJudgeIds.size;
  const candidates = applications.filter(
    application => !selectedSlot?.judge_ids.some(
      judgeId => String(judgeId) === String(application.judge_id),
    ),
  );
  const groups = new Map();
  for (const slot of schedule) {
    const group = getPhaseGroup(slot);
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group).push(slot);
  }
  const phaseGroups = [...groups.entries()];

  const assignJudge = judgeId => {
    if (!selectedSlot) return;
    updateScenario(currentScenario => {
      const currentJudgeIds = currentScenario.assignmentOverrides[selectedSlot.id]
        || selectedSlot.judge_ids;
      if (currentJudgeIds.includes(judgeId)) return {};
      return {
        assignmentOverrides: {
          ...currentScenario.assignmentOverrides,
          [selectedSlot.id]: [...currentJudgeIds, judgeId],
        },
      };
    });
    updateScenario({ notice: 'Изменение добавлено в локальный сценарий.' });
  };

  const removeJudge = judgeId => {
    if (!selectedSlot) return;
    updateScenario(currentScenario => {
      const currentJudgeIds = currentScenario.assignmentOverrides[selectedSlot.id]
        || selectedSlot.judge_ids;
      return {
        assignmentOverrides: {
          ...currentScenario.assignmentOverrides,
          [selectedSlot.id]: currentJudgeIds.filter(id => id !== judgeId),
        },
      };
    });
    updateScenario({ notice: 'Изменение добавлено в локальный сценарий.' });
  };

  const handleAllocate = async (action = 'analyze') => {
    setLoadingAnalysis(true);
    setAnalysisErrorState({ tournamentId: competitionId, error: '' });
    updateScenario({ aiResult: null, allocation: null });
    try {
      const request = {
        tournament_id: competitionId,
        action,
        selected_slot_id: action === 'analyze' ? activeSlotId || null : null,
      };
      const { data: proposal } = await apiClient.post('/allocation/propose', request);
      updateScenario({ allocation: proposal });
      const { data } = await apiClient.post('/allocate', request);
      updateScenario({ aiResult: data });
    } catch (error) {
      setAnalysisErrorState({
        tournamentId: competitionId,
        error: getSpreadsheetError(error),
      });
    } finally {
      setLoadingAnalysis(false);
    }
  };

  const handleSave = async () => {
    setIsSaving(true);
    try {
      await apiClient.put(
        `/allocation/${encodeURIComponent(competitionId)}/decisions`,
        {
          assignments: assignmentOverrides,
          allocation,
        },
      );
      navigate(`/organizer/tournaments/${competitionId}/saved`, {
        state: {
          tournament,
          selectedSlotId: activeSlotId,
          aiResult,
          allocation,
          assignmentOverrides,
          returnTo: location.pathname,
        },
      });
    } catch (error) {
      setAnalysisErrorState({
        tournamentId: competitionId,
        error: getSpreadsheetError(error),
      });
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <div className="organizer-dashboard">
      <header className="organizer-header">
        <div className="organizer-brand">
          <div className="organizer-brand-mark">USN</div>
          <span>Панель организатора</span>
        </div>
        {tournament && (
          <div className="organizer-header-actions">
            <div className="organizer-tournament-label">
              {tournament.title}
            </div>
            <span className="organizer-header-count">
              Участников назначено <b>{assignedJudgeCount}</b>
            </span>
            <span className="organizer-header-count">
              Без назначений <b>{unassignedSlotCount}</b>
            </span>
            <button
              className="organizer-applications-link"
              onClick={() => navigate(
                `/organizer/tournaments/${competitionId}/applications`,
                { state: { tournament, returnTo: location.pathname } },
              )}
            >
              К заявкам <span>→</span>
            </button>
          </div>
        )}
      </header>

      {loadingTournament && (
        <p className="spreadsheet-state">Загружаем расписание...</p>
      )}
      {tournamentError && (
        <p className="spreadsheet-state error" role="alert">{tournamentError}</p>
      )}

      {!loadingTournament && !tournamentError && tournament && (
        <>
          <section className="organizer-page-meta">
            <div className="organizer-event-date">
              <CalendarDays size={15} />
              {tournament.dates.length
                ? tournament.dates.join(' · ')
                : 'Дата не указана'}
            </div>
            <strong>{tournament.format}</strong>
            <span className="organizer-response-count">
              Заявки судей · <b>{applications.length}</b>
            </span>
          </section>

          <section className="organizer-legend">
            <span><i className="assigned" /> Есть назначения или предложение</span>
            <span><i className="unassigned" /> Назначений нет</span>
            <span><i className="selected" /> Выбранный слот</span>
          </section>

          <main className="organizer-dashboard-main">
            <section className="organizer-panel organizer-timeline-panel">
              <div className="organizer-panel-heading">
                <div>
                  <h2>Сетка расписания</h2>
                  <p className="organizer-source-meta">
                    Источник: {tournament.source_sheet || 'настроенный источник'}
                  </p>
                </div>
                <span className="organizer-source-tag">{schedule.length} слотов</span>
              </div>

              {tournament.problematic_slots && (
                <details className="organizer-problem-note">
                  <summary>Примечание турнира</summary>
                  <p>{tournament.problematic_slots}</p>
                </details>
              )}

              {schedule.length === 0 ? (
                <p className="spreadsheet-state">Для турнира нет записей расписания.</p>
              ) : (
                <div className="organizer-timeline-groups">
                  {phaseGroups.map(([phase, slots]) => (
                    <section className="organizer-timeline-group" key={phase}>
                      <h3>{phase}</h3>
                      <div className="organizer-time-grid">
                        {slots.map(slot => (
                          <button
                            className={[
                              'organizer-time-chip',
                              slot.assigned_judge_count > 0 ? 'assigned' : 'unassigned',
                              activeSlotId === slot.id ? 'selected' : '',
                            ].filter(Boolean).join(' ')}
                            key={slot.id}
                            type="button"
                            title={`${slot.time} · ${slot.assigned_judge_count} назначено`}
                            aria-pressed={activeSlotId === slot.id}
                            onClick={() => {
                              updateScenario({ selectedSlotId: slot.id, aiResult: null });
                              setAnalysisErrorState({ tournamentId: competitionId, error: '' });
                            }}
                          >
                            <strong>{slot.time || 'Время не указано'}</strong>
                            <span>{slot.assigned_judge_count} назначено</span>
                          </button>
                        ))}
                      </div>
                    </section>
                  ))}
                </div>
              )}

              <div className="organizer-selected-slot">
                {selectedSlot ? (
                  <div>
                    <h4>{selectedSlot.time} · {selectedSlot.phase || 'Этап не указан'}</h4>
                    <p>
                      {selectedSlot.match_count
                        ? formatMatchCount(selectedSlot.match_count)
                        : 'Игровой блок не указан'}
                      {' · '}{selectedSlot.assigned_judge_count} назначено
                    </p>
                  </div>
                ) : (
                  <div>
                    <h4>Слот не выбран</h4>
                    <p>Выберите время в сетке, чтобы посмотреть состав.</p>
                  </div>
                )}
              </div>

              {unassignedSlotCount > 0 && (
                <p className="organizer-unassigned-note">
                  <AlertTriangle size={15} />
                  Игровых слотов без назначений: {unassignedSlotCount}. Проектная норма: 5 судей для экспресса или 9 для остальных форматов, плюс резерв.
                </p>
              )}
            </section>

            <section className="organizer-panel organizer-assignment-panel">
              <div className="organizer-panel-heading">
                <div>
                  <h2>Состав судей</h2>
                  <p className="organizer-source-meta">
                    {selectedSlot
                      ? `Выбран слот · ${selectedSlot.time}`
                      : 'Сначала выберите слот в сетке'}
                  </p>
                </div>
                {selectedSlot && (
                  <span className="organizer-assignment-count">
                    {selectedSlot.assigned_judge_count}
                  </span>
                )}
              </div>

              <p className="organizer-local-note">
                Черновик сохраняется в панели организатора. Внешние назначения турнира не изменяются.
              </p>

              {selectedSlot ? (
                <>
                  <section className="organizer-roster-section">
                    <div className="organizer-roster-heading">
                      <h3>Назначены в слот</h3>
                      <span>{selectedSlot.judge_ids.length}</span>
                    </div>
                    {selectedSlot.judge_ids.length ? (
                      <div className="organizer-roster-grid">
                        {selectedSlot.judge_ids.map(judgeId => {
                          const application = applications.find(
                            item => String(item.judge_id) === String(judgeId),
                          );
                          return (
                            <article className="organizer-judge-card assigned" key={judgeId}>
                              <button
                                type="button"
                                className="organizer-judge-profile"
                                disabled={!application}
                                onClick={() => application && navigate(
                                  `/organizer/tournaments/${competitionId}/applications/${encodeURIComponent(application.id)}`,
                                  {
                                    state: {
                                      application,
                                      tournament,
                                      returnTo: location.pathname,
                                    },
                                  },
                                )}
                              >
                                <b>ID участника: {judgeId}</b>
                                <small>
                                  {application
                                    ? `ID заявки: ${application.id}`
                                    : 'Заявка не найдена'}
                                </small>
                              </button>
                              <button
                                type="button"
                                className="organizer-remove-judge"
                                aria-label={`Убрать судью ${judgeId}`}
                                onClick={() => removeJudge(judgeId)}
                              >
                                Убрать
                              </button>
                            </article>
                          );
                        })}
                      </div>
                    ) : (
                      <p className="organizer-empty-roster">Для слота пока нет предложенных назначений.</p>
                    )}
                  </section>

                  <section className="organizer-roster-section candidates">
                    <div className="organizer-roster-heading">
                      <h3>Другие ответы судей</h3>
                      <span>{candidates.length}</span>
                    </div>
                    <p className="organizer-candidate-hint">
                      Перед добавлением проверьте доступность и занятость в других слотах.
                    </p>
                    {applicationsError ? (
                      <p className="spreadsheet-state error" role="alert">{applicationsError}</p>
                    ) : applicationsLoading ? (
                      <p className="organizer-empty-roster">Загружаем ответы судей...</p>
                    ) : applications.length === 0 ? (
                      <p className="organizer-empty-roster">Ответы судей не найдены.</p>
                    ) : candidates.length === 0 ? (
                      <p className="organizer-empty-roster">Все ответы уже представлены в этом слоте.</p>
                    ) : (
                      <>
                        <div className="organizer-roster-grid">
                          {candidates.slice(0, showAllCandidates ? candidates.length : 3).map(application => (
                            <article className="organizer-judge-card candidate" key={application.id}>
                              <button
                                type="button"
                                className="organizer-judge-profile"
                                onClick={() => navigate(
                                  `/organizer/tournaments/${competitionId}/applications/${encodeURIComponent(application.id)}`,
                                  {
                                    state: {
                                      application,
                                      tournament,
                                      returnTo: location.pathname,
                                    },
                                  },
                                )}
                              >
                                <b>ID участника: {application.user_id}</b>
                                <small>
                                  ID заявки: {application.id} · доступно слотов: {application.availability.length}
                                </small>
                                <small>
                                  {assignedJudgeIds.has(String(application.judge_id))
                                    ? 'Есть в других слотах'
                                    : 'Пока без назначений'}
                                </small>
                              </button>
                              <button
                                type="button"
                                className="organizer-add-judge"
                                onClick={() => assignJudge(application.judge_id)}
                              >
                                + Добавить
                              </button>
                            </article>
                          ))}
                        </div>
                        {candidates.length > 3 && (
                          <button
                            type="button"
                            className="organizer-show-candidates"
                            onClick={() => setShowAllCandidates(current => !current)}
                          >
                            {showAllCandidates ? 'Свернуть список' : `Показать всех · ${candidates.length}`}
                          </button>
                        )}
                      </>
                    )}
                  </section>
                  {scenario.notice && <p className="organizer-scenario-notice">{scenario.notice}</p>}
                </>
              ) : (
                <div className="organizer-assignment-empty">
                  Выберите слот, чтобы посмотреть назначенных судей и ответы-кандидаты.
                </div>
              )}

              <div className="organizer-workflow-actions">
                <button
                  type="button"
                  className="organizer-dashboard-back"
                  onClick={() => navigate('/organizer/tournaments')}
                >
                  ← К турнирам
                </button>
                <Button
                  className="organizer-sync-button"
                  onClick={handleSave}
                  disabled={isSaving}
                >
                  {isSaving ? 'Сохраняем...' : 'Сохранить сценарий'}
                </Button>
              </div>
            </section>

            <section className="organizer-panel organizer-assistant-panel">
              <h2>Пояснение ИИ (LLM)</h2>
              <div className="organizer-shortage-alert">
                <div><AlertTriangle size={18} /> Источник анализа</div>
                <p>
                  Анализ использует настроенный источник расписания; локальные изменения сценария в него не передаются.
                </p>
                <small>
                  LLM получает только агрегированные показатели. Для списка приглашений backend использует оценки из таблицы; имена и контакты не передаются. Доступность, занятость и конфликты интересов нужно проверить вручную.
                </small>
              </div>

              <div className="organizer-ai-explanation">
                <h4>Результат анализа</h4>
                <div>
                  {aiResult ? (
                    <p className="organizer-ai-result">{aiResult.justification}</p>
                  ) : aiError ? (
                    <p className="organizer-ai-error" role="alert">{aiError}</p>
                  ) : loadingAnalysis ? (
                    <p>Сопоставляем доступность из заявок с расписанием турнира.</p>
                  ) : (
                    <p className="organizer-ai-hint">
                      Выберите слот для анализа или запустите анализ всего расписания.
                    </p>
                  )}
                  {aiResult?.summary && (
                    <p className="organizer-ai-summary">
                      Игровых слотов: {aiResult.summary.game_slot_count}; без назначений: {aiResult.summary.slots_without_assignments}.
                    </p>
                  )}
                </div>
              </div>

              {invitationRecommendations && (
                <div className="organizer-ai-explanation">
                  <h4>Кого пригласить</h4>
                  {invitationRecommendations.needed_count === 0 ? (
                    <p className="organizer-ai-summary">
                      По текущему предложению дефицита нет — приглашать дополнительных судей не требуется.
                    </p>
                  ) : (
                    <>
                      <p className="organizer-ai-summary">
                        Не хватает мест: {invitationRecommendations.needed_count}. В рейтинговом списке найдено кандидатов: {invitationRecommendations.candidate_pool_size}.
                      </p>
                      {invitationRecommendations.candidates.length ? (
                        <div className="organizer-ai-invite-list">
                          {invitationRecommendations.candidates.map(candidate => (
                            <article key={candidate.judge_id}>
                              <b>{candidate.judge_id}</b>
                              <span>Средняя оценка: {candidate.average_rating}/3</span>
                              <small>
                                {Object.entries(candidate.ratings).map(([criterion, rating]) => (
                                  <span key={criterion}>
                                    {RATING_LABELS[criterion] || criterion}: {rating}
                                  </span>
                                ))}
                              </small>
                              <small>
                                Нет заявки на этот турнир · занятость не указана · доступность нужно подтвердить · конфликт интересов не проверен
                              </small>
                            </article>
                          ))}
                        </div>
                      ) : (
                        <p className="organizer-ai-summary">
                          В доступных оценках нет кандидатов для приглашения. ИИ не может распределить недостающих судей: дождитесь новых заявок или добавьте кандидата вручную.
                        </p>
                      )}
                      {invitationRecommendations.more_candidates_available && (
                        <p className="organizer-ai-summary">
                          Показаны первые {invitationRecommendations.candidates.length} кандидата по средней оценке.
                        </p>
                      )}
                      {invitationRecommendations.candidates.length > 0 && (
                        <p className="organizer-ai-summary">
                          Это кандидаты для приглашения, а не назначения. Перед распределением вручную проверьте доступность и конфликт интересов.
                        </p>
                      )}
                      <details className="organizer-ai-invitation-template">
                        <summary>Текст приглашения (черновик)</summary>
                        <p>{invitationMessage}</p>
                        <small>Данные для Telegram-ссылки отсутствуют; сообщение автоматически не отправляется.</small>
                      </details>
                    </>
                  )}
                </div>
              )}

              {allocation && (() => {
                const proposedSlot = allocation.slots.find(
                  slot => slot.slot_id === activeSlotId,
                );
                if (!proposedSlot) return null;
                return (
                  <div className="organizer-ai-explanation">
                    <h4>Черновые рекомендации по составу</h4>
                    <p className="organizer-ai-summary">
                      Учитываются доступность, отсутствие пересечений и баланс нагрузки относительно числа доступных слотов; рейтинги не используются.
                      {' '}По заявкам доступны: {proposedSlot.available_candidate_count}.
                      {' '}Слот: {proposedSlot.time}; статус: {proposedSlot.status === 'proposed' ? 'предложение укомплектовано' : 'нужна проверка'}.
                    </p>
                    {Object.entries(proposedSlot.panels).map(([panel, details]) => (
                      <div className="organizer-ai-summary" key={panel}>
                        <b>{details.title}</b>: {details.judge_ids.join(', ') || 'нет назначений'}
                        {details.shortage > 0 && (
                          <span> · не хватает {details.shortage}</span>
                        )}
                        {proposedSlot.suggestions[panel]?.length > 0 && (
                          <small>
                            {' '}Варианты: {proposedSlot.suggestions[panel]
                              .map(candidate => `${candidate.judge_id} — ${candidate.reason}`)
                              .join(' ')}
                          </small>
                        )}
                      </div>
                    ))}
                    <p className="organizer-ai-summary">
                      Резерв: {proposedSlot.reserve.judge_id || 'не найден'}.
                      {' '}Подтвердите предложения вручную; внешние назначения не изменяются.
                    </p>
                    {proposedSlot.suggestions.reserve?.length > 0 && (
                      <p className="organizer-ai-summary">
                        Варианты для резерва: {proposedSlot.suggestions.reserve
                          .map(candidate => `${candidate.judge_id} — ${candidate.reason}`)
                          .join(' ')}
                      </p>
                    )}
                    <p className="organizer-ai-summary">
                      Сравнение с ручной расстановкой: совпадений — {proposedSlot.comparison?.retained_judge_ids?.length || 0};
                      {' '}новых кандидатов — {proposedSlot.comparison?.proposed_only_judge_ids?.length || 0};
                      {' '}ручных назначений вне предложения — {proposedSlot.comparison?.manual_only_judge_ids?.length || 0}.
                    </p>
                  </div>
                );
              })()}

              <div className="organizer-assistant-actions">
                <Button
                  className="organizer-ai-button"
                  onClick={() => handleAllocate('analyze')}
                  disabled={loadingAnalysis || !selectedSlot}
                >
                  {loadingAnalysis ? 'Анализируем...' : 'Анализ выбранного слота'}
                </Button>
                <Button
                  variant="secondary"
                  className="organizer-recalculate-button"
                  onClick={() => handleAllocate('recalculate')}
                  disabled={loadingAnalysis || schedule.length === 0}
                >
                  <RefreshCw size={16} className={loadingAnalysis ? 'animate-spin' : ''} />
                  Всё расписание
                </Button>
              </div>
            </section>
          </main>
        </>
      )}
    </div>
  );
}
