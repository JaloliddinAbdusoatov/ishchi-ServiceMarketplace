from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.views import APIView
from drf_spectacular.utils import extend_schema
from apps.accounts.permissions import IsActiveAccount, IsEmployer
from apps.common.exceptions import ForbiddenActionError
from apps.common.pagination import StandardResultsSetPagination
from apps.common.responses import success_response
from apps.orders.assignments import AssignmentService
from apps.orders.models import AssignmentEvent, ServiceOrder, WorkerAssignment


class AssignmentEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssignmentEvent
        fields = ["id", "actor", "from_status", "to_status", "reason", "created_at"]
        read_only_fields = fields


class AssignmentSerializer(serializers.ModelSerializer):
    worker_name = serializers.CharField(source="worker.full_name", read_only=True)
    order_title = serializers.CharField(source="order.title", read_only=True)
    history = AssignmentEventSerializer(many=True, read_only=True)

    class Meta:
        model = WorkerAssignment
        fields = ["id", "order", "order_title", "worker", "worker_name", "status", "created_at",
            "started_at", "completed_at", "cancelled_at", "cancellation_reason", "legacy_import", "history"]
        read_only_fields = fields


class AssignmentActionSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=["start", "complete", "cancel"])
    reason = serializers.CharField(max_length=500, required=False, default="", allow_blank=True)


class OrderAssignmentListView(APIView):
    permission_classes = [IsActiveAccount]

    @extend_schema(responses=AssignmentSerializer(many=True), tags=["Assignments"])
    def get(self, request, order_id):
        order = get_object_or_404(ServiceOrder, pk=order_id)
        qs = order.assignments.select_related("worker", "order").prefetch_related("history")
        if order.employer.user_id != request.user.pk:
            qs = qs.filter(worker__user=request.user)
            if not qs.exists():
                raise ForbiddenActionError("Only the employer and assigned workers may view assignments.")
        return success_response(data=AssignmentSerializer(qs, many=True).data)


class MyAssignmentListView(APIView):
    permission_classes = [IsActiveAccount]

    @extend_schema(responses=AssignmentSerializer(many=True), tags=["Assignments"])
    def get(self, request):
        qs = WorkerAssignment.objects.filter(worker__user=request.user).select_related("worker", "order").prefetch_related("history").order_by("-id")
        paginator = StandardResultsSetPagination()
        page = paginator.paginate_queryset(qs, request)
        return paginator.get_paginated_response(AssignmentSerializer(page, many=True).data)


class AssignmentActionView(APIView):
    permission_classes = [IsEmployer]

    @extend_schema(request=AssignmentActionSerializer, responses=AssignmentSerializer, tags=["Assignments"])
    def post(self, request, order_id, assignment_id):
        serializer = AssignmentActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        assignment = AssignmentService.transition(order_id, assignment_id, request.user, **serializer.validated_data)
        return success_response(data=AssignmentSerializer(assignment).data)
