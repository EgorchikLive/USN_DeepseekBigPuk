import apiClient from './client';

const ROLE_LABELS = { adviser: 'Секундант', player: 'Игрок', viewer: 'Зритель', judge: 'Судья' };

export function roleLabel(role) {
  return ROLE_LABELS[role] || 'Игрок';
}

// Собирает тело заявки так же, как раньше делал экран «Проверка заявки».
export function buildRegistrationPayload(state) {
  const tournament = state.tournament;
  const profile = state.profile || {};
  const currentRole = state.role === 'judge'
    ? 'Voter'
    : state.role.charAt(0).toUpperCase() + state.role.slice(1);

  return {
    competition_id: String(state.competitionId || tournament?.id || ''),
    email: profile.email,
    phone: profile.phone,
    full_name: profile.full_name,
    company: profile.company,
    club: profile.club,
    position: profile.position,
    country: profile.country,
    city: profile.city,
    current_role: currentRole,
    linked_participant_id: state.player || null,
    combined: Boolean(state.combined),
    time_slot_ids: state.role === 'judge'
      ? (state.slots || []).map(slotId => {
        const slot = tournament?.schedule?.find(item => item.id === slotId);
        return Number(slot?.time_slot_id ?? slotId);
      })
      : [],
  };
}

export async function submitRegistration(state) {
  const { data } = await apiClient.post('/registration/', buildRegistrationPayload(state));
  return data;
}
