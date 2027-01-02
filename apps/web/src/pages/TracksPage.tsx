import { useState } from "react";

import {
  decideOntologyAssociation,
  fetchOntologyAssociations,
  fetchOntologyTrackDetail,
  fetchOntologyTracks,
  fetchOntologyTrackTimeline,
  mergeOntologyTracks,
  revertOntologyLineage,
  splitOntologyTrack,
  transitionOntologyTrackStatus,
} from "../api/client";
import type {
  AssociationDecisionRequest,
  ItemList,
  LineageRevertRequest,
  TrackAssociation,
  TrackMergeRequest,
  TrackSplitRequest,
  TrackStatusRequest,
  TrackSummary,
} from "../api/types";
import { type ApiData, useApiData } from "../api/useApiData";
import { TrackWorkbenchSection } from "../components/ontology/TrackWorkbenchSection";

interface SelectedTrackWorkbenchProps {
  tracks: ApiData<ItemList<TrackSummary>>;
  includeClosed: boolean;
  onIncludeClosedChange: (next: boolean) => void;
  activeTrackId: string;
  onSelectTrack: (trackId: string) => void;
  associations: ApiData<ItemList<TrackAssociation>>;
  onReloadLists: () => void;
}

/** 僅在已有選取航跡時掛載明細與時間軸查詢，避免產生空的拒絕請求。 */
function SelectedTrackWorkbench({
  tracks,
  includeClosed,
  onIncludeClosedChange,
  activeTrackId,
  onSelectTrack,
  associations,
  onReloadLists,
}: SelectedTrackWorkbenchProps) {
  const detail = useApiData(`ontology:track:${activeTrackId}`, (signal) =>
    fetchOntologyTrackDetail(activeTrackId, signal),
  );
  const timeline = useApiData(`ontology:timeline:${activeTrackId}`, (signal) =>
    fetchOntologyTrackTimeline(activeTrackId, signal),
  );

  function reloadAll() {
    onReloadLists();
    detail.reload();
    timeline.reload();
  }

  return (
    <TrackWorkbenchSection
      tracks={tracks}
      includeClosed={includeClosed}
      onIncludeClosedChange={onIncludeClosedChange}
      selectedTrackId={activeTrackId}
      onSelectTrack={onSelectTrack}
      detail={detail}
      timeline={timeline}
      associations={associations}
      onReload={reloadAll}
      onStatusChange={async (trackId: string, request: TrackStatusRequest) => {
        await transitionOntologyTrackStatus(trackId, request);
        reloadAll();
      }}
      onMergeTracks={async (request: TrackMergeRequest) => {
        await mergeOntologyTracks(request);
        reloadAll();
      }}
      onSplitTrack={async (trackId: string, request: TrackSplitRequest) => {
        await splitOntologyTrack(trackId, request);
        reloadAll();
      }}
      onRevertLineage={async (lineageId: string, request: LineageRevertRequest) => {
        await revertOntologyLineage(lineageId, request);
        reloadAll();
      }}
      onDecideAssociation={async (
        associationId: string,
        request: AssociationDecisionRequest,
      ) => {
        await decideOntologyAssociation(associationId, request);
        reloadAll();
      }}
    />
  );
}

export function TracksPage() {
  const [includeClosed, setIncludeClosed] = useState(false);
  const [selectedTrackId, setSelectedTrackId] = useState<string | null>(null);

  const tracks = useApiData(`ontology:tracks:${includeClosed}`, (signal) =>
    fetchOntologyTracks({ include_closed: includeClosed }, signal),
  );
  const associations = useApiData("ontology:associations", (signal) =>
    fetchOntologyAssociations({}, signal),
  );

  const activeTrackId = selectedTrackId ?? tracks.data?.items[0]?.track_id ?? null;

  function reloadLists() {
    tracks.reload();
    associations.reload();
  }

  if (activeTrackId !== null) {
    return (
      <SelectedTrackWorkbench
        tracks={tracks}
        includeClosed={includeClosed}
        onIncludeClosedChange={setIncludeClosed}
        activeTrackId={activeTrackId}
        onSelectTrack={setSelectedTrackId}
        associations={associations}
        onReloadLists={reloadLists}
      />
    );
  }

  return (
    <TrackWorkbenchSection
      tracks={tracks}
      includeClosed={includeClosed}
      onIncludeClosedChange={setIncludeClosed}
      selectedTrackId={null}
      onSelectTrack={setSelectedTrackId}
      detail={null}
      timeline={null}
      associations={associations}
      onReload={reloadLists}
      onStatusChange={async (trackId, request) => {
        await transitionOntologyTrackStatus(trackId, request);
        reloadLists();
      }}
      onMergeTracks={async (request) => {
        await mergeOntologyTracks(request);
        reloadLists();
      }}
      onSplitTrack={async (trackId, request) => {
        await splitOntologyTrack(trackId, request);
        reloadLists();
      }}
      onRevertLineage={async (lineageId, request) => {
        await revertOntologyLineage(lineageId, request);
        reloadLists();
      }}
      onDecideAssociation={async (associationId, request) => {
        await decideOntologyAssociation(associationId, request);
        reloadLists();
      }}
    />
  );
}
