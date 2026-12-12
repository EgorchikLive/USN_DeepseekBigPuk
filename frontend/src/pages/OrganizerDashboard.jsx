import { useCallback, useEffect, useMemo, useState } from 'react';
import { useLocation, useNavigate, useParams } from 'react-router-dom';
import { AlertTriangle, CalendarDays, RefreshCw } from 'lucide-react';
import { Button } from '../components/UI';
import apiClient from '../api/client';
import {
  fetchJudgeApplications,
  fetchTournament,
  getSpreadsheetError,
} from '../api/spreadsheet';

const SLOT_STATUS_LABELS = {
  green: 'Комплект полный',
  yellow: 'Есть кандидаты для проверки',
  red: 'Кандидатов недостаточно',
  proposed: 'Предложение укомплектовано',
  needs_review: 'Нужна проверка',
};
const SLOT_STATUS_SHORT_LABELS = {
  green: 'Полный',
  yellow: 'Проверить',
  red: 'Дефицит',
};
const COLLEGIUM_LABELS = {
  hiring: 'Нанимающиеся на работу',
  negotiating: 'Отправляющие на переговоры',
  trusting: 'Доверяющие собственность',
  general: 'Коллегия экспресса',
  reserve: 'Резерв',
};
const INVITATION_STATUS_LABELS = {
  proposed: 'Предложено',
  sent: 'Отправлено',
  accepted: 'Согласился',
  declined: 'Отказался',
};
const INVITATION_ACTIONS = [
  ['proposed', 'Предложить'],
  ['sent', 'Отметить: отправлено'],
  ['accepted', 'Согласился'],
  ['declined', 'Отказался'],
];

function invitationMessage(candidate, tournament, slot, collegium) {
  const name = candidate.name || '{имя}';
  const date = slot.date || tournament.dates?.join(', ') || '{дата}';
  return `Здравствуйте, ${name}! Приглашаем вас судить турнир ${tournament.title} ${date}, слот ${slot.time}, коллегия ${COLLEGIUM_LABELS[collegium] || collegium}. Подтвердите, пожалуйста, участие.`;
}

function telegramUrl(value) {
  const text = String(value || '').trim();
  if (!text) return '';
  try {
    const url = new URL(text);
    if (url.protocol === 'https:' && url.hostname === 't.me') {
      return url.toString();
    }
  } catch {
    const handle = text.replace(/^@/, '');
    if (/^[a-zA-Z0-9_]{5,32}$/.test(handle)) {
      return `https://t.me/${handle}`;
    }
  }
  return '';
}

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

function normalizeRoleAssignments(assignments) {
  if (Array.isArray(assignments)) {
    return { unassigned: assignments.map(String) };
  }
  if (!assignments || typeof assignments !== 'object') return {};
  return Object.fromEntries(
    Object.entries(assignments)
      .filter(([, judgeIds]) => Array.isArray(judgeIds))
      .map(([role, judgeIds]) => [role, judgeIds.map(String)]),
  );
}

function normalizeAssignmentMap(assignments) {
  if (!assignments || typeof assignments !== 'object') return {};
  return Object.fromEntries(
    Object.entries(assignments)
      .map(([slotId, roles]) => [slotId, normalizeRoleAssignments(roles)]),
  );
}

function flattenRoleAssignments(assignments) {
  return Object.values(normalizeRoleAssignments(assignments)).flat();
}

function allocationRoleAssignments(proposal) {
  const roles = Object.fromEntries(
    Object.entries(proposal?.panels || {}).map(([role, panel]) => [
      role,
      (panel.judge_ids || []).map(String),
    ]),
  );
  roles.reserve = proposal?.reserve?.judge_id
    ? [String(proposal.reserve.judge_id)]
    : [];
  return roles;
}

function statusForAssignments(proposal, roleAssignments) {
  if (!proposal) return null;
  const assignedIds = new Set(flattenRoleAssignments(roleAssignments));
  const proposedRoles = allocationRoleAssignments(proposal);
  const candidates = new Set();
  let missing = 0;
  const countRole = (role, required) => {
    const roleIds = roleAssignments[role] || [];
    const openSeats = Math.max(required - roleIds.length, 0);
    missing += openSeats;
    if (!openSeats) return;
    (proposal.candidates?.[role] || []).forEach(candidate => {
      if (!assignedIds.has(String(candidate.judge_id))) {
        candidates.add(String(candidate.judge_id));
      }
    });
    (proposedRoles[role] || []).forEach(judgeId => {
      if (!assignedIds.has(judgeId)) candidates.add(judgeId);
    });
  };
  Object.entries(proposal.panels || {}).forEach(([role, panel]) => {
    countRole(role, panel.required);
  });
  countRole('reserve', proposal.reserve?.required || 1);
  if (!missing) return 'green';
  return candidates.size >= missing ? 'yellow' : 'red';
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
  const isPast = Boolean(tournament?.is_past);
  const [scenarios, setScenarios] = useState({});
  const initialScenario = useMemo(() => ({
    selectedSlotId: location.state?.selectedSlotId || location.state?.selectedSlot?.id || '',
    aiResult: location.state?.aiResult || null,
    allocation: location.state?.allocation || null,
    assignmentOverrides: normalizeAssignmentMap(
      location.state?.assignmentOverrides,
    ),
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
  const invitationRecommendations = isPast
    ? null
    : aiResult?.invitation_recommendations
      || allocation?.invitation_recommendations;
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
  const [showManualBaseline, setShowManualBaseline] = useState(false);
  const [manualCollegium, setManualCollegium] = useState('');
  const [isSaving, setIsSaving] = useState(false);
  const [isUpdatingInvitation, setIsUpdatingInvitation] = useState(false);
  const [invitationState, setInvitationState] = useState({
    tournamentId: null,
    invitations: [],
    error: '',
  });
  const invitations = invitationState.tournamentId === competitionId
    ? invitationState.invitations
    : [];
  const invitationsError = invitationState.tournamentId === competitionId
    ? invitationState.error
    : '';
  const [allocationStatusFilter, setAllocationStatusFilter] = useState('all');

  const updateScenario = useCallback(updates => {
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
  }, [competitionId, initialScenario]);

  useEffect(() => {
    let active = true;
    const tournamentPromise = fetchTournament(competitionId)
      .then(data => {
        if (active) {
          setSourceState({
            tournamentId: competitionId,
            tournament: data,
            error: '',
          });
        }
        return data;
      })
      .catch(error => {
        if (active) {
          setSourceState({
            tournamentId: competitionId,
            tournament: null,
            error: getSpreadsheetError(error),
          });
        }
        return null;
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
              assignmentOverrides: normalizeAssignmentMap(
                data.decision.assignments,
              ),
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

    apiClient.get(
      `/allocation/${encodeURIComponent(competitionId)}/invitations`,
    )
      .then(async ({ data }) => {
        if (!active) return;
        const savedInvitations = data.invitations || [];
        setInvitationState({
          tournamentId: competitionId,
          invitations: savedInvitations,
          error: '',
        });
        const loadedTournament = savedInvitations.length
          ? await tournamentPromise
          : null;
        if (active && loadedTournament && !loadedTournament.is_past) {
          try {
            const { data: proposal } = await apiClient.post(
              '/allocation/propose',
              { tournament_id: competitionId },
            );
            if (active) updateScenario({ allocation: proposal });
          } catch (error) {
            if (active) {
              setAnalysisErrorState({
                tournamentId: competitionId,
                error: getSpreadsheetError(error),
              });
            }
          }
        }
      })
      .catch(error => {
        if (active) {
          setInvitationState({
            tournamentId: competitionId,
            invitations: [],
            error: getSpreadsheetError(error),
          });
        }
      });

    return () => { active = false; };
  }, [competitionId, initialScenario, updateScenario]);

  const schedule = (tournament?.schedule || []).map(slot => {
    const proposal = isPast
      ? null
      : allocation?.slots.find(item => item.slot_id === slot.id);
    const manualBaselineJudgeIds = (
      proposal?.manual_baseline?.judge_ids || slot.judge_ids || []
    ).map(String);
    const roleAssignments = isPast || showManualBaseline
      ? { unassigned: manualBaselineJudgeIds }
      : assignmentOverrides[slot.id]
        ? normalizeRoleAssignments(assignmentOverrides[slot.id])
        : proposal
          ? allocationRoleAssignments(proposal)
          : { unassigned: manualBaselineJudgeIds };
    const judgeIds = flattenRoleAssignments(roleAssignments);
    return {
      ...slot,
      assignment_by_role: roleAssignments,
      manual_baseline_judge_ids: manualBaselineJudgeIds,
      judge_ids: judgeIds,
      assigned_judge_count: judgeIds.length,
      allocation_status: showManualBaseline
        ? null
        : statusForAssignments(proposal, roleAssignments),
    };
  });
  const firstProblemSlotId = isPast ? null : allocation?.slots.find(
    slot => slot.status === 'yellow' || slot.status === 'red',
  )?.slot_id;
  const activeSlotId = schedule.some(slot => slot.id === selectedSlotId)
    ? selectedSlotId
    : firstProblemSlotId
    || schedule.find(slot => slot.match_count > 0)?.id
    || schedule[0]?.id
    || '';
  const selectedSlot = schedule.find(slot => slot.id === activeSlotId) || null;
  const manualRoles = /экспресс/i.test(tournament?.format || '')
    ? ['general', 'reserve']
    : ['hiring', 'negotiating', 'trusting', 'reserve'];
  const selectedManualRole = manualRoles.includes(manualCollegium)
    ? manualCollegium
    : manualRoles[0];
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
  const filteredSchedule = schedule.filter(slot => (
    allocationStatusFilter === 'all'
    || (
      allocationStatusFilter === 'problematic'
      && (slot.allocation_status === 'yellow' || slot.allocation_status === 'red')
    )
    || slot.allocation_status === allocationStatusFilter
  ));
  for (const slot of filteredSchedule) {
    const group = getPhaseGroup(slot);
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group).push(slot);
  }
  const phaseGroups = [...groups.entries()];
  const allocationStatusCounts = schedule.reduce(
    (counts, slot) => {
      if (slot.allocation_status in counts) {
        counts[slot.allocation_status] += 1;
      }
      return counts;
    },
    { green: 0, yellow: 0, red: 0 },
  );

  const assignJudge = (judgeId, collegium) => {
    if (!selectedSlot || showManualBaseline) return;
    updateScenario(currentScenario => {
      const currentRoles = normalizeRoleAssignments(
        currentScenario.assignmentOverrides[selectedSlot.id]
          || selectedSlot.assignment_by_role,
      );
      if (Object.values(currentRoles).some(ids => ids.includes(String(judgeId)))) {
        return {};
      }
      const required = allocation?.requirements?.[collegium]
        ?? (collegium === 'reserve' ? 1 : /экспресс/i.test(tournament?.format || '') ? 5 : 3);
      if ((currentRoles[collegium] || []).length >= required) {
        return {
          notice: `Место в коллегии «${COLLEGIUM_LABELS[collegium]}» уже занято. Сначала уберите судью из этой коллегии.`,
        };
      }
      return {
        assignmentOverrides: {
          ...currentScenario.assignmentOverrides,
          [selectedSlot.id]: {
            ...currentRoles,
            [collegium]: [
              ...(currentRoles[collegium] || []),
              String(judgeId),
            ],
          },
        },
        notice: 'Изменение добавлено в локальный сценарий.',
      };
    });
  };

  const removeJudge = (judgeId, collegium) => {
    if (!selectedSlot || showManualBaseline) return;
    updateScenario(currentScenario => {
      const currentRoles = normalizeRoleAssignments(
        currentScenario.assignmentOverrides[selectedSlot.id]
          || selectedSlot.assignment_by_role,
      );
      return {
        assignmentOverrides: {
          ...currentScenario.assignmentOverrides,
          [selectedSlot.id]: {
            ...currentRoles,
            [collegium]: (currentRoles[collegium] || [])
              .filter(id => id !== String(judgeId)),
          },
        },
        notice: 'Изменение добавлено в локальный сценарий.',
      };
    });
  };

  const handleAllocate = async (action = 'analyze') => {
    if (isPast) return;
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
      setShowManualBaseline(false);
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

  const handleInvitationStatus = async (
    slotId,
    candidate,
    collegium,
    status,
  ) => {
    const currentOverride = assignmentOverrides[slotId];
    if (status === 'accepted' && currentOverride) {
      const currentRoles = normalizeRoleAssignments(currentOverride);
      const assignedRole = Object.entries(currentRoles).find(([, judgeIds]) => (
        judgeIds.includes(String(candidate.judge_id))
      ))?.[0];
      const required = allocation?.requirements?.[collegium] ?? 1;
      if (assignedRole && assignedRole !== collegium && assignedRole !== 'unassigned') {
        setAnalysisErrorState({
          tournamentId: competitionId,
          error: 'Судья уже назначен в другую коллегию этого слота.',
        });
        return;
      }
      if (!assignedRole && (currentRoles[collegium] || []).length >= required) {
        setAnalysisErrorState({
          tournamentId: competitionId,
          error: `В ручном составе коллегии «${COLLEGIUM_LABELS[collegium]}» нет свободного места. Уберите судью или измените состав перед подтверждением.`,
        });
        return;
      }
    }
    setIsUpdatingInvitation(true);
    setAnalysisErrorState({ tournamentId: competitionId, error: '' });
    const previousInvitation = invitations.find(
      invitation => invitation.slot_id === slotId
        && invitation.judge_id === candidate.judge_id,
    );
    try {
      const { data } = await apiClient.put(
        `/allocation/${encodeURIComponent(competitionId)}/invitations`,
        {
          slot_id: slotId,
          judge_id: candidate.judge_id,
          collegium,
          status,
        },
      );
      setInvitationState(current => ({
        tournamentId: competitionId,
        error: '',
        invitations: [
          ...(current.tournamentId === competitionId
            ? current.invitations
            : []).filter(invitation => !(
            invitation.slot_id === slotId
            && invitation.judge_id === candidate.judge_id
          )),
          data.invitation,
        ],
      }));
      const { data: proposal } = await apiClient.post('/allocation/propose', {
        tournament_id: competitionId,
      });
      updateScenario(currentScenario => {
        const overrides = currentScenario.assignmentOverrides;
        const currentOverride = overrides[slotId];
        if (!currentOverride) return {
          allocation: proposal,
          aiResult: null,
        };
        const nextSlotOverride = normalizeRoleAssignments(currentOverride);
        if (status === 'accepted') {
          Object.keys(nextSlotOverride).forEach(role => {
            if (role !== collegium) {
              nextSlotOverride[role] = nextSlotOverride[role].filter(
                judgeId => judgeId !== String(candidate.judge_id),
              );
            }
          });
          nextSlotOverride[collegium] = [
            ...new Set([
              ...(nextSlotOverride[collegium] || []),
              String(candidate.judge_id),
            ]),
          ];
        } else if (previousInvitation?.status === 'accepted') {
          nextSlotOverride[collegium] = (
            nextSlotOverride[collegium] || []
          ).filter(judgeId => judgeId !== String(candidate.judge_id));
        }
        return {
          allocation: proposal,
          aiResult: null,
          assignmentOverrides: {
            ...overrides,
            [slotId]: nextSlotOverride,
          },
        };
      });
    } catch (error) {
      setAnalysisErrorState({
        tournamentId: competitionId,
        error: getSpreadsheetError(error),
      });
    } finally {
      setIsUpdatingInvitation(false);
    }
  };

  const copyInvitation = async (candidate, slot, collegium) => {
    try {
      await navigator.clipboard.writeText(
        invitationMessage(candidate, tournament, slot, collegium),
      );
      updateScenario({ notice: 'Текст приглашения скопирован.' });
    } catch (error) {
      setAnalysisErrorState({
        tournamentId: competitionId,
        error: `Не удалось скопировать приглашение: ${error.message}`,
      });
    }
  };

  const handleSave = async () => {
    if (isPast) return;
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
          {isPast && (
            <p className="organizer-archive-note">
              Турнир завершён. Доступен только просмотр расстановки из таблицы.
            </p>
          )}

          <section className="organizer-legend">
            <span><i className="selected" /> Выбранный слот</span>
            <span><i className="status-green" /> Комплект полный</span>
            <span><i className="status-yellow" /> Есть кандидаты</span>
            <span><i className="status-red" /> Кандидатов недостаточно</span>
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

              {allocation && !isPast && (
                <div className="organizer-allocation-status">
                  <label>
                    Фильтр статуса
                    <select
                      value={allocationStatusFilter}
                      onChange={event => setAllocationStatusFilter(event.target.value)}
                    >
                      <option value="all">Все слоты</option>
                      <option value="problematic">Только проблемные</option>
                      <option value="green">Комплект полный</option>
                      <option value="yellow">Есть кандидаты</option>
                      <option value="red">Кандидатов недостаточно</option>
                    </select>
                  </label>
                  <div aria-label="Сводка статусов распределения">
                    <span className="green">{allocationStatusCounts.green} полных</span>
                    <span className="yellow">{allocationStatusCounts.yellow} требуют проверки</span>
                    <span className="red">{allocationStatusCounts.red} без достаточных кандидатов</span>
                  </div>
                </div>
              )}
              {allocation && !isPast && (
                <label className="organizer-baseline-toggle">
                  <input
                    type="checkbox"
                    checked={showManualBaseline}
                    onChange={event => setShowManualBaseline(event.target.checked)}
                  />
                  Сравнить с ручной расстановкой из таблицы
                </label>
              )}

              {tournament.problematic_slots && (
                <details className="organizer-problem-note">
                  <summary>Заметки организатора из таблицы</summary>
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
                              slot.allocation_status || '',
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
                            <span>
                              {slot.allocation_status
                                ? SLOT_STATUS_SHORT_LABELS[slot.allocation_status]
                                : `${slot.assigned_judge_count} назначено`}
                            </span>
                          </button>
                        ))}
                        {filteredSchedule.length === 0 && (
                          <p className="organizer-empty-roster">
                            Нет слотов с выбранным статусом.
                          </p>
                        )}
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
                {isPast
                  ? 'Архивный турнир открыт только для просмотра.'
                  : 'Черновик сохраняется в панели организатора. Внешние назначения турнира не изменяются.'}
              </p>

              {selectedSlot ? (
                <>
                  <section className="organizer-roster-section">
                    <div className="organizer-roster-heading">
                      <h3>
                        {showManualBaseline
                          ? 'Ручная расстановка из таблицы'
                          : 'Назначения по коллегиям'}
                      </h3>
                      <span>{selectedSlot.judge_ids.length}</span>
                    </div>
                    {Object.entries(selectedSlot.assignment_by_role).map(
                      ([collegium, judgeIds]) => (
                        <div className="organizer-roster-collegium" key={collegium}>
                          <div className="organizer-roster-heading">
                            <h4>{COLLEGIUM_LABELS[collegium] || 'Без указанной коллегии'}</h4>
                            <span>{judgeIds.length}</span>
                          </div>
                          {judgeIds.length ? (
                            <div className="organizer-roster-grid">
                              {judgeIds.map(judgeId => {
                                const application = applications.find(
                                  item => String(item.judge_id) === String(judgeId),
                                );
                                const invitation = invitations.find(item => (
                                  item.slot_id === selectedSlot.id
                                  && item.judge_id === String(judgeId)
                                ));
                                return (
                                  <article className="organizer-judge-card assigned" key={`${collegium}-${judgeId}`}>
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
                                      {invitation && (
                                        <small>
                                          Приглашение: {INVITATION_STATUS_LABELS[invitation.status]}
                                        </small>
                                      )}
                                    </button>
                                    {!isPast && !showManualBaseline && (
                                      <button
                                        type="button"
                                        className="organizer-remove-judge"
                                        aria-label={`Убрать судью ${judgeId}`}
                                        onClick={() => removeJudge(judgeId, collegium)}
                                      >
                                        Убрать
                                      </button>
                                    )}
                                    {!isPast && !showManualBaseline && invitation?.status === 'accepted' && (
                                      <button
                                        type="button"
                                        className="organizer-remove-judge"
                                        onClick={() => handleInvitationStatus(
                                          selectedSlot.id,
                                          { judge_id: String(judgeId) },
                                          invitation.collegium,
                                          'declined',
                                        )}
                                      >
                                        Отказался
                                      </button>
                                    )}
                                  </article>
                                );
                              })}
                            </div>
                          ) : (
                            <p className="organizer-empty-roster">Место свободно.</p>
                          )}
                        </div>
                      ),
                    )}
                  </section>

                  {!isPast && !showManualBaseline && <section className="organizer-roster-section candidates">
                    <div className="organizer-roster-heading">
                      <h3>Другие ответы судей</h3>
                      <span>{candidates.length}</span>
                    </div>
                    <label className="organizer-collegium-select">
                      Назначить в коллегию
                      <select
                        value={selectedManualRole}
                        onChange={event => setManualCollegium(event.target.value)}
                      >
                        {manualRoles.map(role => (
                          <option value={role} key={role}>
                            {COLLEGIUM_LABELS[role]}
                          </option>
                        ))}
                      </select>
                    </label>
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
                                onClick={() => assignJudge(
                                  application.judge_id,
                                  selectedManualRole,
                                )}
                              >
                                + В {COLLEGIUM_LABELS[selectedManualRole]}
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
                  </section>}
                  {scenario.notice && <p className="organizer-scenario-notice">{scenario.notice}</p>}
                </>
              ) : (
                <div className="organizer-assignment-empty">
                  Выберите слот, чтобы посмотреть назначенных судей и ответы-кандидаты.
                </div>
              )}

              {!isPast && <div className="organizer-workflow-actions">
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
              </div>}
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
                        Не хватает мест: {invitationRecommendations.needed_count}. Кандидатов для проверки: {invitationRecommendations.candidate_pool_size}.
                      </p>
                      {invitationRecommendations.candidate_pool_size === 0 && (
                        <p className="organizer-ai-summary">
                          В доступных оценках нет кандидатов для приглашения. ИИ не может распределить недостающих судей: дождитесь новых заявок или добавьте кандидата вручную.
                        </p>
                      )}
                      <p className="organizer-ai-summary">
                        Кандидаты показаны отдельно по каждой коллегии в карточке выбранного слота; предложения нужно подтвердить вручную.
                      </p>
                    </>
                  )}
                </div>
              )}
              {invitationsError && !isPast && (
                <p className="organizer-ai-error" role="alert">
                  Не удалось загрузить статусы приглашений: {invitationsError}
                </p>
              )}

              {allocation && !isPast && (() => {
                const proposedSlot = allocation.slots.find(
                  slot => slot.slot_id === activeSlotId,
                );
                if (!proposedSlot) return null;
                return (
                  <div className="organizer-ai-explanation">
                    <h4>Черновые рекомендации по составу</h4>
                    <p className="organizer-ai-summary">
                      Учитываются доступность, клубные конфликты, отсутствие пересечений и оценки по коллегиям; нагрузка распределяется между подходящими судьями.
                      {' '}По заявкам доступны: {proposedSlot.available_candidate_count}.
                      {' '}Слот: {proposedSlot.time}; статус: {SLOT_STATUS_LABELS[proposedSlot.status] || proposedSlot.status}.
                    </p>
                    {proposedSlot.unrated_judge_ids?.length > 0 && (
                      <p className="organizer-ai-summary">
                        Нет оценки: {proposedSlot.unrated_judge_ids.join(', ')}.
                      </p>
                    )}
                    {proposedSlot.excluded_by_conflict?.length > 0 && (
                      <p className="organizer-ai-summary">
                        Исключены по клубу: {proposedSlot.excluded_by_conflict.join(', ')}.
                      </p>
                    )}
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
                        {proposedSlot.candidates?.[panel]?.length > 0 && (
                          <ul className="organizer-slot-candidates">
                            {proposedSlot.candidates[panel].map(candidate => (
                              <li key={candidate.judge_id}>
                                <div className="organizer-invite-candidate">
                                  <b>{candidate.name || candidate.judge_id}</b>
                                  <small>
                                    {candidate.judge_id}
                                    {' · '}
                                    {candidate.rating === null
                                      ? 'оценки нет'
                                      : `${candidate.rating}/3`}
                                    {' · '}
                                    {candidate.reason}
                                    {candidate.conflict_status === 'unknown'
                                      ? ' · конфликт не проверен'
                                      : ''}
                                  </small>
                                  {candidate.invitation_status && (
                                    <small>
                                      Статус: {INVITATION_STATUS_LABELS[candidate.invitation_status]}
                                    </small>
                                  )}
                                  <details>
                                    <summary>Текст приглашения</summary>
                                    <textarea
                                      readOnly
                                      aria-label="Текст приглашения"
                                      value={invitationMessage(
                                        candidate,
                                        tournament,
                                        selectedSlot,
                                        panel,
                                      )}
                                    />
                                  </details>
                                  {telegramUrl(candidate.telegram) && (
                                    <a
                                      href={telegramUrl(candidate.telegram)}
                                      target="_blank"
                                      rel="noreferrer"
                                    >
                                      Открыть Telegram
                                    </a>
                                  )}
                                  <button
                                    type="button"
                                    onClick={() => copyInvitation(candidate, selectedSlot, panel)}
                                  >
                                    Копировать текст
                                  </button>
                                  <div className="organizer-invite-actions">
                                    {INVITATION_ACTIONS.map(([status, label]) => (
                                      <button
                                        type="button"
                                        key={status}
                                        disabled={isUpdatingInvitation}
                                        aria-pressed={candidate.invitation_status === status}
                                        onClick={() => handleInvitationStatus(
                                          proposedSlot.slot_id,
                                          candidate,
                                          panel,
                                          status,
                                        )}
                                      >
                                        {label}
                                      </button>
                                    ))}
                                  </div>
                                </div>
                              </li>
                            ))}
                          </ul>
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
                    {proposedSlot.candidates?.reserve?.length > 0 && (
                      <ul className="organizer-slot-candidates">
                        {proposedSlot.candidates.reserve.map(candidate => (
                          <li key={candidate.judge_id}>
                            <div className="organizer-invite-candidate">
                              <b>{candidate.name || candidate.judge_id}</b>
                              <small>
                                {candidate.judge_id}
                                {' · '}
                                {candidate.rating === null
                                  ? 'оценки нет'
                                  : `${candidate.rating}/3`}
                                {' · '}
                                {candidate.reason}
                                {candidate.conflict_status === 'unknown'
                                  ? ' · конфликт не проверен'
                                  : ''}
                              </small>
                              {candidate.invitation_status && (
                                <small>
                                  Статус: {INVITATION_STATUS_LABELS[candidate.invitation_status]}
                                </small>
                              )}
                              <details>
                                <summary>Текст приглашения</summary>
                                <textarea
                                  readOnly
                                  aria-label="Текст приглашения"
                                  value={invitationMessage(
                                    candidate,
                                    tournament,
                                    selectedSlot,
                                    'reserve',
                                  )}
                                />
                              </details>
                              {telegramUrl(candidate.telegram) && (
                                <a
                                  href={telegramUrl(candidate.telegram)}
                                  target="_blank"
                                  rel="noreferrer"
                                >
                                  Открыть Telegram
                                </a>
                              )}
                              <button
                                type="button"
                                onClick={() => copyInvitation(candidate, selectedSlot, 'reserve')}
                              >
                                Копировать текст
                              </button>
                              <div className="organizer-invite-actions">
                                {INVITATION_ACTIONS.map(([status, label]) => (
                                  <button
                                    type="button"
                                    key={status}
                                    disabled={isUpdatingInvitation}
                                    aria-pressed={candidate.invitation_status === status}
                                    onClick={() => handleInvitationStatus(
                                      proposedSlot.slot_id,
                                      candidate,
                                      'reserve',
                                      status,
                                    )}
                                  >
                                    {label}
                                  </button>
                                ))}
                              </div>
                            </div>
                          </li>
                        ))}
                      </ul>
                    )}
                    <p className="organizer-ai-summary">
                      Сравнение с ручной расстановкой: совпадений — {proposedSlot.comparison?.retained_judge_ids?.length || 0};
                      {' '}новых кандидатов — {proposedSlot.comparison?.proposed_only_judge_ids?.length || 0};
                      {' '}ручных назначений вне предложения — {proposedSlot.comparison?.manual_only_judge_ids?.length || 0}.
                    </p>
                  </div>
                );
              })()}

              {!isPast && <div className="organizer-assistant-actions">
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
                  Распределить все
                </Button>
              </div>}
            </section>
          </main>
        </>
      )}
    </div>
  );
}
